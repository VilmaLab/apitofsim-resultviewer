"""Rate views use cached curves and share the Explorer's event selection."""

import json
from types import SimpleNamespace

import duckdb
import numpy as np
import polars as pl
import pytest
from apitofsim.api import Histogram, Q_
from apitofsim.workflow.db import PathwayRateCurve
from bokeh.document import Document
from bokeh.models import (
    CheckboxGroup,
    Div,
    GroupBox,
    LinearScale,
    LogScale,
    Range1d,
    Select,
    Span,
)

from apitofresview.plotting.explorer import build_document, rates, session
from apitofresview.plotting.explorer.details import render_choices, render_details

from .helpers import cohort, event


class CachedCurve(SimpleNamespace):
    rate_at = PathwayRateCurve.rate_at


class RateDatabase:
    def __init__(self):
        self.reads = []

    def events_query(self, **kwargs):
        return duckdb.sql(
            "select 1 as realization_id, 'init' as event_type, 0.0::double as rot_energy, 0.0::double as vibrational_energy where false"
        )

    def pathway_rate_curves(self, run, parent, *, result_id, all_pathways):
        self.reads.append((run, parent, result_id, all_pathways))
        return [
            CachedCurve(
                pathway_id=id,
                participating=id == 7,
                bonding_energy=Q_(bond, "J"),
                histogram=Histogram(
                    Q_(np.array([1, 2, 3]) * 1e-20, "J"), np.array([0.0, 10.0, 100.0])
                ),
            )
            for id, bond in [(7, 1e-20), (8, 8e-20)]
        ]

    def collision_profile_inputs(self, **kwargs):
        return {}, object()


class EnergyDatabase(RateDatabase):
    def __init__(self):
        super().__init__()
        self.energy_reads = []

    def events_query(self, **kwargs):
        self.energy_reads.append(kwargs)
        return duckdb.sql("""
            select * from (values
                (1, 'init', 1e-20, 1e-20),
                (1, 'collision', 1e-19, 1e-19),
                (1, 'postcollision', 4e-20, 3e-20),
                (1, 'postcollision', 4e-20, 4e-20),
                (1, 'fragmentation', 2e-19, 1e-19),
                (2, 'init', 2e-20, 1e-20),
                (2, 'postcollision', null, 2e-20),
                (2, 'postcollision', 'NaN'::double, 2e-20),
                (2, 'escape', 1e-19, 1e-19)
            ) as e(realization_id, event_type, rot_energy, vibrational_energy)
        """)


def rate_frames():
    members, events, pathways, regions = cohort(
        [1, 2],
        event(1, "collision", 1, 0, 0),
        event(2, "fragmentation", 1, 1, 2, 7),
        event(3, "escape", 2, 1, 5),
    )
    events = events.with_columns(
        pl.Series("rot_energy", [1e-20, 2e-20, None]),
        pl.Series("vibrational_energy", [2e-20, 3e-20, None]),
        pl.Series(
            "velocity", [dict(x=3.0, y=4.0, z=5.0), dict(x=6.0, y=7.0, z=8.0), None]
        ),
    )
    pathways = pl.concat(
        [pathways, pl.DataFrame({"pathway_id": [8], "pathway": ["Parent → C + D"]})]
    )
    return members, events, pathways, regions


def check(doc, label):
    return next(w for w in doc.select({"type": CheckboxGroup}) if w.labels == [label])


def select_pathways(doc, *ids, cluster=1):
    doc.roots[0].children[1].text = json.dumps(["pathways", [cluster, ids]])


def select(doc, id):
    plot = doc.select_one({"name": "events"})
    source = next(
        r.data_source
        for r in plot.renderers
        if hasattr(r, "data_source") and id in r.data_source.data.get("id", [])
    )
    source.selected.indices = [source.data["id"].index(id)]


@pytest.fixture
def rate_doc(monkeypatch):
    monkeypatch.setattr(session, "load_data", lambda *args: rate_frames())
    db = RateDatabase()
    doc = Document()
    build_document(db, doc, 1, 1)
    return doc, db


def test_lazy_energy_densities_share_bins_with_independent_scales(monkeypatch):
    monkeypatch.setattr(session, "load_data", lambda *args: rate_frames())
    db = EnergyDatabase()
    doc = Document()
    build_document(db, doc, 1, 1)
    show = check(doc, "Fragmentation rate")
    select(doc, 1)
    assert db.energy_reads == []
    show.active = [0]
    chart = doc.get_model_by_name("pathway_rates")
    assert isinstance(chart.extra_y_scales["density"], LinearScale)
    bounds = chart.extra_y_ranges["density"]
    assert bounds.start == 0
    assert bounds.end == pytest.approx(1.05 / 3e-20)
    assert chart.x_range.end >= 8e-20
    axis = chart.right[0]
    assert axis.axis_label == "Probability density"
    assert axis.ticker.ticks == []
    pooled_bars = doc.get_model_by_name("all_energies")
    selected_bars = doc.get_model_by_name("selected_energies")
    assert selected_bars.y_range_name == "density"
    assert isinstance(chart.extra_y_scales[pooled_bars.y_range_name], LinearScale)
    pooled_bounds = chart.extra_y_ranges[pooled_bars.y_range_name]
    pooled = pooled_bars.data_source
    selected = selected_bars.data_source
    assert pooled_bounds.start == 0
    assert pooled_bounds.end == max(pooled.data["top"]) < bounds.end
    for source in (pooled, selected):
        np.testing.assert_allclose(source.data["left"], [2e-20, 5e-20])
        np.testing.assert_allclose(source.data["right"], [5e-20, 8e-20])

    def mass(source):
        return source.data["top"] * (source.data["right"] - source.data["left"])

    np.testing.assert_allclose(mass(pooled), [0.5, 0.5])
    np.testing.assert_allclose(mass(selected), [1 / 3, 2 / 3])
    previous = selected.data["top"]
    select(doc, 2)
    assert selected.data["top"] is previous
    select(doc, 3)
    np.testing.assert_allclose(mass(selected), [1, 0])
    assert chart.extra_y_ranges["density"] is bounds
    assert bounds.end == pytest.approx(1.05 / 3e-20)
    doc.roots[0].children[1].text = '["clear", null]'
    np.testing.assert_array_equal(mass(selected), [0, 0])
    np.testing.assert_allclose(mass(pooled), [0.5, 0.5])
    select_pathways(doc, 7, 8)
    show.active = []
    show.active = [0]
    check(doc, "Logarithmic rates").active = []
    assert db.energy_reads == [dict(run_id=1, parent=1)]


def test_energy_summary_and_missing():
    members, events, _, _ = rate_frames()
    members = members.with_row_index("realization_number", offset=1)
    for render in (
        lambda summary: render_details(members, events, 1, summarise_energy=summary),
        lambda summary: render_choices(
            events.with_columns(pl.lit(1).alias("realization_number")),
            summarise_energy=summary,
        ),
    ):
        html = render(True)
        assert "Internal energy (J)" in html and "Rotational energy" not in html
        assert "<td>3e-20</td>" in html and "<td>—</td>" in html
        html = render(False)
        assert "Rotational energy (J)" in html and "Vibrational energy (J)" in html
        assert "Internal energy" not in html


def test_rate_selection_modes_and_layout(rate_doc):
    doc, db = rate_doc
    show = check(doc, "Fragmentation rate")
    assert not check(doc, "Facet by history").visible
    assert show.visible and not show.active and not db.reads
    main = doc.select_one({"name": "events"})
    main.x_range.start, main.x_range.end = 1, 2
    select(doc, 1)
    assert show.visible and not show.active and not db.reads
    show.active = [0]
    assert doc.get_model_by_name("details_layout").active == 0
    chart = doc.select_one({"name": "pathway_rates"})
    assert isinstance(chart.y_scale, LogScale)
    assert np.isnan(chart.renderers[0].data_source.data["y"][0])
    marker = chart.select_one({"type": Span})
    assert marker.location == pytest.approx(3e-20, abs=1e-32)
    assert chart.title.text == "Fragmentation rate"
    assert chart.xaxis.axis_label == "Internal energy (J)"
    assert doc.get_model_by_name("rate_plots").children == [chart]
    assert chart.height == 260
    np.testing.assert_allclose(
        chart.renderers[0].data_source.data["x"], np.array([2, 3, 4]) * 1e-20
    )
    color = chart.renderers[0].glyph.line_color
    select_pathways(doc, 7, 8)
    chart = doc.select_one({"name": "pathway_rates"})
    assert chart.renderers[0].glyph.line_color == color
    assert sorted(m.location for m in chart.select({"type": Span})) == pytest.approx(
        [3e-20], abs=1e-32
    )
    assert len(chart.renderers) == 2
    assert chart.x_range is not main.x_range
    check(doc, "Logarithmic rates").active = []
    assert all(
        isinstance(p.y_scale, LinearScale)
        for p in doc.select({"name": "pathway_rates"})
    )
    bridge = doc.roots[0].children[1]
    bridge.text = '["inspect", "2"]'
    assert sorted(
        m.location
        for p in doc.select({"name": "pathway_rates"})
        for m in p.select({"type": Span})
    ) == pytest.approx([5e-20], abs=1e-32)
    check(doc, "Summarise energy").active = []
    assert len(db.reads) == 1
    assert doc.select_one({"name": "events"}) is main
    assert (main.x_range.start, main.x_range.end) == (1, 2)
    doc.get_model_by_name("details_layout").active = 1
    assert show.active
    select(doc, 3)
    assert show.active
    assert all(
        not m.visible
        for p in doc.select({"name": "pathway_rates"})
        for m in p.select({"type": Span})
    )
    doc.get_model_by_name("details_layout").active = 0
    assert show.active


def test_collision_velocity_scales_and_coordinates(rate_doc, monkeypatch):
    doc, db = rate_doc
    calls = []

    def frequency(z, velocity, **kwargs):
        calls.append((z.copy(), velocity))
        return Q_(np.full(len(z), sum(velocity) + 1.0), "1/s")

    prepared = []
    monkeypatch.setattr(rates, "skimmer", lambda config: prepared.append(config))
    monkeypatch.setattr(
        rates,
        "collision_profile",
        lambda *args, **kwargs: SimpleNamespace(frequency=frequency),
    )
    main = doc.select_one({"name": "events"})
    main.x_range.start, main.x_range.end = 1, 2
    check(doc, "Gas collision rate").active = [0]
    chart = doc.select_one({"name": "collision_rates"})
    assert chart.x_range is main.x_range
    assert isinstance(chart.y_range, Range1d)
    assert calls[-1][1] == [0, 0, 0]
    assert doc.select_one({"name": "collision_velocity"}).text == "v = 0 m/s"
    assert not doc.select_one({"name": "collision_event_marker"}).visible
    assert not doc.select_one({"name": "collision_event_readout"}).visible
    assert isinstance(chart.y_scale, LogScale)
    select(doc, 1)
    assert calls[-1][1] == [3, 4, 5]
    assert doc.select_one({"name": "collision_event_marker"}).visible
    assert doc.select_one({"name": "collision_event_marker"}).location == 0
    readout = doc.select_one({"name": "collision_event_readout"})
    assert readout.visible and readout.y == 13 and readout.text == "13 s⁻¹"
    check(doc, "Fragmentation rate").active = [0]
    fragmentation = doc.select_one({"name": "fragmentation_readout"})
    assert fragmentation.visible and fragmentation.y == pytest.approx(10)
    assert fragmentation.x == pytest.approx(3e-20, abs=1e-32)
    assert fragmentation.text == "10 s⁻¹"
    show_values = check(doc, "Show readoff values")
    assert show_values.active == [0]
    show_values.active = []
    assert not fragmentation.visible
    assert not doc.select_one({"name": "collision_event_readout"}).visible
    assert doc.select_one({"name": "collision_event_marker"}).visible
    assert doc.select_one({"name": "pathway_rates"}).select_one({"type": Span}).visible
    show_values.active = [0]
    assert fragmentation.visible
    assert doc.select_one({"name": "collision_event_readout"}).visible
    doc.roots[0].children[1].text = '["inspect", "2"]'
    assert not fragmentation.visible  # Above the cached rate curve.
    assert calls[-1][1] == [6, 7, 8]
    bounds = (chart.y_range.start, chart.y_range.end)
    doc.roots[0].children[1].text = '["inspect", "2"]'
    assert (chart.y_range.start, chart.y_range.end) == bounds
    assert (
        doc.select_one({"name": "collision_velocity"}).text
        == f"v = {np.linalg.norm([6, 7, 8]):.6g} m/s"
    )
    check(doc, "Logarithmic rates").active = []
    assert isinstance(doc.select_one({"name": "collision_rates"}).y_scale, LinearScale)
    assert isinstance(doc.select_one({"name": "pathway_rates"}).y_scale, LinearScale)
    assert doc.select_one({"name": "events"}) is main
    assert (main.x_range.start, main.x_range.end) == (1, 2)
    select(doc, 3)
    source = doc.select_one({"name": "collision_rates_source"})
    assert len(source.data["rate"]) == 0
    assert any("no velocity" in d.text for d in doc.select({"type": Div}))
    doc.roots[0].children[1].text = '["clear", null]'
    assert calls[-1][1] == [0, 0, 0]
    mode = next(w for w in doc.select({"type": Select}) if w.title == "X coordinate")
    mode.value = "physical"
    source = doc.select_one({"name": "collision_rates_source"})
    np.testing.assert_allclose(source.data["x"], calls[-1][0] * 1000)
    mode.value = "time"
    assert check(doc, "Gas collision rate").disabled
    assert check(doc, "Gas collision rate").active
    mode.value = "schematic"
    assert not check(doc, "Gas collision rate").disabled
    assert len(prepared) == 1


def test_collision_exact_readout_and_facet_spacing(monkeypatch):
    members, events, pathways, regions = rate_frames()
    position = 2.12345
    events = events.with_columns(
        pl.when(pl.col("id") == 2).then(position).otherwise(pl.col("z")).alias("z")
    )
    monkeypatch.setattr(
        session, "load_data", lambda *args: (members, events, pathways, regions)
    )
    doc = Document()
    build_document(RateDatabase(), doc, 1, 1)
    monkeypatch.setattr(rates, "skimmer", lambda config: None)
    monkeypatch.setattr(
        rates,
        "collision_profile",
        lambda *args, **kwargs: SimpleNamespace(
            frequency=lambda z, velocity, **kwargs: Q_(z**2 + 1, "1/s"),
        ),
    )
    check(doc, "Gas collision rate").active = [0]
    chart = doc.select_one({"name": "collision_rates"})
    main = doc.select_one({"name": "events"})
    assert chart.margin == main.margin == 0
    select(doc, 1)
    doc.roots[0].children[1].text = '["inspect", "2"]'
    readout = doc.select_one({"name": "collision_event_readout"})
    assert readout.y == pytest.approx(position**2 + 1)
    assert readout.text == f"{position**2 + 1:.4g} s⁻¹"
    source = doc.select_one({"name": "collision_rates_source"})
    assert source.data["rate"][list(source.data["x"]).index(readout.x)] == readout.y
    check(doc, "Facet pathways").active = [0]
    assert doc.select_one({"name": "collision_rates"}).margin is None
    assert all(p.margin is None for p in doc.select({"name": "events"}))
    doc.roots[0].children[1].text = '["clear", null]'
    assert not doc.select_one({"name": "collision_event_marker"}).visible
    assert not doc.select_one({"name": "collision_event_readout"}).visible


def test_rate_only_colors_follow_the_full_pathway_catalog(monkeypatch):
    from apitofresview.plotting.explorer.plot import PATHWAY_COLORS

    members, events, pathways, regions = rate_frames()
    # An unobserved pathway from a different parent has no curve in this view.
    pathways = pl.concat(
        [pathways, pl.DataFrame({"pathway_id": [9], "pathway": ["Other → X + Y"]})]
    )
    monkeypatch.setattr(
        session, "load_data", lambda *args: (members, events, pathways, regions)
    )
    doc = Document()
    build_document(RateDatabase(), doc, 1, 1)
    check(doc, "Fragmentation rate").active = [0]
    select_pathways(doc, 8)
    line = doc.get_model_by_name("pathway_rates").renderers[0]
    assert line.glyph.line_color == PATHWAY_COLORS[2]
    assert (
        doc.get_model_by_name("rate_count").tags[1][1]["color"] == line.glyph.line_color
    )
    select_pathways(doc, 7, 8)
    assert doc.get_model_by_name("pathway_rates").renderers[1] is line


def test_rates_before_selection_and_custom(rate_doc):
    doc, db = rate_doc
    show = check(doc, "Fragmentation rate")
    views = next(
        group for group in doc.select({"type": GroupBox}) if group.title == "Views"
    )
    assert views.child.children[-1] is show
    show.active = [0]
    count = doc.get_model_by_name("rate_count")
    assert count.visible and count.label == "1/2 pathways selected"
    chart = doc.get_model_by_name("pathway_rates")
    assert not chart.select_one({"type": Span}).visible
    assert len(chart.renderers) == 1
    chart.x_range.start = 1e-20
    select_pathways(doc, 7, 8)
    assert count.visible and count.label == "2/2 pathways selected"
    assert doc.get_model_by_name("pathway_rates") is chart
    assert chart.x_range.start == 1e-20
    assert len(chart.renderers) == 2
    select(doc, 1)
    assert chart.select_one({"type": Span}).visible
    show.active = []
    show.active = [0]
    assert count.visible and len(chart.renderers) == 2
    select_pathways(doc)
    assert count.label == "0/2 pathways selected"
    assert doc.get_model_by_name("pathway_rates") is None
    select_pathways(doc, 7)
    assert count.visible and len(chart.renderers) == 1
    assert len(chart.legend[0].items) == 1
    assert len(db.reads) == 1


def test_chooser_keeps_rates_visible(rate_doc):
    doc, _ = rate_doc
    select(doc, 1)
    check(doc, "Fragmentation rate").active = [0]
    source = next(
        r.data_source
        for r in doc.select_one({"name": "events"}).renderers
        if hasattr(r, "data_source") and 1 in r.data_source.data.get("id", [])
    )
    source.selected.indices = [source.data["id"].index(1), source.data["id"].index(2)]
    assert check(doc, "Fragmentation rate").visible
    assert check(doc, "Fragmentation rate").active
    doc.roots[0].children[1].text = '["choose", "2"]'
    assert check(doc, "Fragmentation rate").visible
    assert check(doc, "Fragmentation rate").active


def test_unavailable_inputs_stay_local(rate_doc, monkeypatch):
    doc, db = rate_doc

    def unavailable(*args, **kwargs):
        raise ValueError("Missing provenance")

    monkeypatch.setattr(db, "pathway_rate_curves", unavailable)
    monkeypatch.setattr(db, "collision_profile_inputs", unavailable)
    select(doc, 1)
    check(doc, "Fragmentation rate").active = [0]
    check(doc, "Gas collision rate").active = [0]
    assert any(
        "Rate curves unavailable: Missing provenance" in d.text
        for d in doc.select({"type": Div})
    )
    assert any(
        "Collision rates unavailable: Missing provenance" in d.text
        for d in doc.select({"type": Div})
    )
    assert doc.select_one({"name": "events"}) is not None


def test_zero_and_missing_curves(rate_doc, monkeypatch):
    doc, db = rate_doc
    curves = db.pathway_rate_curves(1, 1, result_id=10, all_pathways=True)
    curves[0].histogram.y[:] = 0
    curves[1].histogram = None
    monkeypatch.setattr(db, "pathway_rate_curves", lambda *args, **kwargs: curves)
    select(doc, 1)
    check(doc, "Fragmentation rate").active = [0]
    assert any("No positive rates" in d.text for d in doc.select({"type": Div}))
    select_pathways(doc, 7, 8)
    assert any(
        "Rate curve unavailable: Parent → C + D" in d.text
        for d in doc.select({"type": Div})
    )
    check(doc, "Logarithmic rates").active = []
    assert not any("No positive rates" in d.text for d in doc.select({"type": Div}))
    assert list(
        doc.select_one({"name": "pathway_rates"}).renderers[0].data_source.data["y"]
    ) == [0, 0, 0]


def test_shared_log_rates_use_largest_curve_minimum(rate_doc, monkeypatch):
    doc, db = rate_doc
    curves = db.pathway_rate_curves(1, 1, result_id=10, all_pathways=True)
    curves[0].histogram.y = np.array([0.0, 1e-6, 100.0])
    curves[1].histogram.y = np.array([0.0, 10.0, 200.0])
    monkeypatch.setattr(db, "pathway_rate_curves", lambda *args, **kwargs: curves)
    select(doc, 1)
    select_pathways(doc, 7, 8)
    check(doc, "Fragmentation rate").active = [0]
    chart = doc.select_one({"name": "pathway_rates"})
    assert chart.y_range.start == pytest.approx(10 / 1.2)
    assert chart.y_range.end == pytest.approx(200 * 1.2)
    check(doc, "Logarithmic rates").active = []
    assert all(p.y_range.start == 0 for p in doc.select({"name": "pathway_rates"}))


def test_fragmentation_readouts_thresholds_and_coincident_values(rate_doc, monkeypatch):
    doc, db = rate_doc
    curves = db.pathway_rate_curves(1, 1, result_id=10, all_pathways=True)
    monkeypatch.setattr(db, "pathway_rate_curves", lambda *args, **kwargs: curves)
    select(doc, 1)
    select_pathways(doc, 7, 8)
    check(doc, "Fragmentation rate").active = [0]
    labels = list(doc.select({"name": "fragmentation_readout"}))
    assert sum(label.visible for label in labels) == 1
    check(doc, "Logarithmic rates").active = []
    assert sorted(
        label.y
        for label in doc.select({"name": "fragmentation_readout"})
        if label.visible
    ) == pytest.approx([0, 10])
    curves[1].bonding_energy = curves[0].bonding_energy
    check(doc, "Logarithmic rates").active = [0]
    labels = list(doc.select({"name": "fragmentation_readout"}))
    assert all(label.visible for label in labels)
    assert len({label.y_offset for label in labels}) == 2
    assert all(label.visible for label in doc.select({"name": "fragmentation_readout"}))
    select(doc, 3)
    assert not any(
        label.visible for label in doc.select({"name": "fragmentation_readout"})
    )


def test_collision_before_after_selection_keeps_spatial_highlight(monkeypatch):
    from .helpers import collision_cohort

    monkeypatch.setattr(session, "load_data", lambda *args: collision_cohort())
    monkeypatch.setattr(rates, "skimmer", lambda config: None)
    monkeypatch.setattr(
        rates,
        "collision_profile",
        lambda *args, **kwargs: SimpleNamespace(
            frequency=lambda z, velocity, **kwargs: Q_(
                np.full(len(z), sum(velocity)), "1/s"
            )
        ),
    )
    doc = Document()
    build_document(RateDatabase(), doc, 1, 1)
    check(doc, "Gas collision rate").active = [0]
    select(doc, 1)
    select_pathways(doc, 7, 8)
    check(doc, "Fragmentation rate").active = [0]
    main = doc.select_one({"name": "events"})
    highlight = next(
        r.data_source
        for r in main.renderers
        if getattr(r.glyph, "line_color", None) == "#f59e0b"
    )
    before_highlight = dict(highlight.data)
    before_position = doc.select_one({"name": "collision_event_marker"}).location
    before_rates = (
        doc.select_one({"name": "collision_rates_source"}).data["rate"].copy()
    )
    before_energy = (
        doc.select_one({"name": "pathway_rates"}).select_one({"type": Span}).location
    )
    assert before_energy == pytest.approx(2e-20, abs=1e-32)
    doc.roots[0].children[1].text = '["inspect", "2"]'
    assert highlight.data == before_highlight
    assert (
        doc.select_one({"name": "collision_event_marker"}).location == before_position
    )
    after_rates = doc.select_one({"name": "collision_rates_source"}).data["rate"]
    np.testing.assert_allclose(after_rates, before_rates + 1)
    assert doc.select_one({"name": "pathway_rates"}).select_one(
        {"type": Span}
    ).location == pytest.approx(3e-20, abs=1e-32)
    doc.roots[0].children[1].text = '["inspect", "1"]'
    assert highlight.data == before_highlight
    assert (
        doc.select_one({"name": "pathway_rates"}).select_one({"type": Span}).location
        == before_energy
    )
    assert not any(
        d.visible and "Selected hidden event" in d.text
        for d in doc.select({"type": Div})
    )
