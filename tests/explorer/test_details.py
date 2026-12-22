"""Explorer details behavior."""

from xml.etree import ElementTree

import polars as pl
import pytest

from apitofresview.plotting.explorer.details import render_choices, render_details

from .helpers import cohort, event


def test_details_use_cohort_number_and_convert_units():
    realizations, events, _, _ = cohort(
        [16052], event(42, "collision", 16052, 2e-9, 0.003)
    )
    events = events.with_columns(
        pl.Series("velocity", [{"x": -3.0, "y": 4.0, "z": -12.0}]),
        pl.Series("omega", [{"x": 2.0, "y": -3.0, "z": 6.0}]),
        pl.lit(7).alias("particle_index"),
    )
    selected = realizations.with_row_index("realization_number", offset=1)
    details = render_details(selected, events, 42)
    assert "Realization #1</h3>" in details
    assert "Result #" not in details and "disabled" not in details
    assert (
        "<td>2</td><td>3</td><td>5000</td><td>-12</td><td>5</td><td>7</td>" in details
    )
    assert all(
        f"<th>{heading}</th>" in details
        for heading in (
            "Axial velocity (m/s)",
            "Radial speed (m/s)",
            "Angular speed (rad/s)",
        )
    )
    assert "Particle index" not in details and "Pathway ID" not in details
    cartesian = render_details(selected, events, 42, radial=False)
    assert (
        "<td>2</td><td>3000</td><td>4000</td><td>3</td><td>-3</td><td>4</td><td>-12</td><td>2</td><td>-3</td><td>6</td>"
        in cartesian
    )
    assert all(
        f"<th>{label} {axis} ({unit})</th>" in cartesian
        for label, unit in (("Velocity", "m/s"), ("Angular velocity", "rad/s"))
        for axis in "xyz"
    )
    assert "Radial speed" not in cartesian and "Angular speed" not in cartesian
    assert "Particle index" not in cartesian and "Pathway ID" not in cartesian


def test_details_format_missing_values_and_rejected_collision():
    members, events, _, _ = cohort(
        [1], event(1, "collision", 1, 0, 0), event(2, "escape", 1, 1, 5)
    )
    members = members.with_row_index("realization_number", offset=1)
    events = events.with_columns(
        pl.Series("velocity", [{"x": 1.0, "y": 2.0, "z": 3.0}, None]),
        pl.Series("omega", [{"x": 4.0, "y": 5.0, "z": 6.0}, None]),
        pl.Series("accepted", [False, None]),
    )
    html = render_details(members, events, 1)
    assert "Angular speed (rad/s)" in html
    assert "rejected collision" in html and "<td>—</td>" in html
    assert 'id="event-1" style="background:#fde68a"' in html


def test_details_escape_fate_and_prompt_when_unselected():
    members, events, _, _ = cohort([1], event(1, "collision", 1, 0, 0))
    members = members.with_row_index("realization_number", offset=1).with_columns(
        pl.lit("A < B & C").alias("fate")
    )
    assert "<em>A &lt; B &amp; C</em>" in render_details(members, events, None)
    assert (
        render_details(members.head(0), events.head(0), None)
        == "<p><em>Click an event to inspect its realization.</em></p>"
    )


def test_choices_share_detail_columns_and_show_cohort_numbers():
    _, events, _, _ = cohort(
        [16052, 16053],
        event(42, "collision", 16052, 2e-9, 0.003),
        event(43, "escape", 16053, 3e-9, 0.004),
    )
    events = events.with_columns(
        pl.Series("accepted", [False, None]),
        pl.Series("realization_number", [1, 2]),
    )
    html = render_choices(events)
    assert "<th>#</th><th>Type</th><th>Time (ns)</th>" in html
    assert "<th>Axial dist. (mm)</th>" in html
    assert "Collision accepted" not in html
    assert 'data-realization="16052" data-event="42"' in html
    assert 'data-realization="16053" data-event="43"' in html
    assert 'in realization #1">1</button>' in html
    assert 'in realization #2">2</button>' in html
    assert "16052</button>" not in html
    assert "<td>rejected collision</td><td>2</td><td>3</td><td>5000</td>" in html
    cartesian = render_choices(events, radial=False)
    assert all(f"<th>{axis} (mm)</th>" in cartesian for axis in "xyz")
    assert "Axial dist." not in cartesian


@pytest.mark.parametrize("radial", [True, False])
@pytest.mark.parametrize("summarise_energy", [True, False])
@pytest.mark.parametrize("selected_event", [1, 2, 3, None])
def test_collision_rows_share_only_common_cells(
    radial, summarise_energy, selected_event
):
    from .helpers import collision_cohort

    members, events, _, _ = collision_cohort()
    html = render_details(
        members.with_row_index("realization_number", offset=1),
        events,
        selected_event,
        radial=radial,
        summarise_energy=summarise_energy,
    )
    table = ElementTree.fromstring("<div>" + html + "</div>")
    before, after = (table.find(f".//tr[@id='event-{id}']") for id in (1, 2))
    shared = before.findall('td[@rowspan="2"]')
    assert len(shared) == (6 if radial else 7)
    assert ["".join(cell.itertext()) for cell in shared][-2:] == ["0.5", "-100"]
    assert before.get("style") == (
        "background:#fde68a" if selected_event == 1 else "background:white"
    )
    assert after.get("style") == (
        "background:#fde68a" if selected_event == 2 else "background:white"
    )
    assert all(
        cell.get("style")
        == ("background:#fde68a" if selected_event in (1, 2) else None)
        for cell in shared
    )
    assert after.find(".//button").get("aria-label") == "Inspect event #2"
    assert len(before.findall("td")) == len(table.findall(".//th"))
    assert len(after.findall("td")) == len(table.findall(".//th")) - len(shared)
    assert (
        "3e-20" in "".join(after.itertext())
        if summarise_energy
        else "2e-20" in "".join(after.itertext())
    )
    assert not table.find(".//tr[@id='event-4']").findall(
        "td[@rowspan]"
    )  # Older/unknown acceptance.
    assert table.find(".//tr[@id='event-5']").find(".//button").text == "postcollision"
