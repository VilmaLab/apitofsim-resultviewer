"""Peak labels render and follow the page's shared spectrogram setting."""

from importlib.resources import files
from math import sqrt

import pandas as pd
import pytest
from bokeh.document import Document
from bokeh.embed import file_html
from bokeh.models import GlyphRenderer, Segment, Text
from bokeh.resources import INLINE
from playwright.sync_api import expect

from apitofresview.plotting.spectrogram import (
    build_spectrogram,
    matplotlib_spectrogram,
    spectrogram_json,
)


@pytest.fixture(scope="module", autouse=True)
def headless_matplotlib():
    import matplotlib

    matplotlib.use("Agg")


@pytest.mark.parametrize("backend", ["matplotlib", "bokeh"])
@pytest.mark.parametrize("labels", [True, False])
def test_peak_labels(backend, labels):
    df = pd.DataFrame(
        {
            "product_id": [2, 3, 1],
            "atomic_mass": [40.0, 60.0, 100.0],
            "intensity": [0.4, 0.0, 0.6],
            "product_name": ["Product A", "Neutral", "Parent"],
        }
    )
    if backend == "matplotlib":
        figure = matplotlib_spectrogram(df, labels=labels, scale="sum")
        assert {
            side for side, spine in figure.axes[0].spines.items() if spine.get_visible()
        } == {"left", "bottom"}
        names = [text.get_text() for text in figure.axes[0].texts]
    else:
        plot = build_spectrogram(df, labels=labels, scale="sum")
        # Hover is drawn last so it stays visible over the selected peak.
        assert [
            (item.data_source.name, item.glyph.line_width, item.glyph.line_color)
            for item in plot.renderers
            if isinstance(item, GlyphRenderer) and isinstance(item.glyph, Segment)
        ] == [
            ("spectrogram_peaks", 1, "black"),
            ("spectrogram_selected", 2, "#1d4ed8"),
            ("spectrogram_active", 2, "#ea580c"),
        ]
        assert plot.outline_line_color is None
        assert not plot.above and not plot.right
        assert {type(tool).__name__ for tool in plot.tools} == {
            "FullscreenTool",
            "SaveTool",
        }
        names = [
            name
            for item in plot.renderers
            if isinstance(item, GlyphRenderer) and isinstance(item.glyph, Text)
            for name in item.data_source.data[item.glyph.text]
        ]
    assert names == (["Product A", "Parent"] if labels else [])


def test_label_checkbox_controls_both_views(page, live_server):
    page.goto(f"{live_server}/experiment/cluster/spectrogram?experiment=1&cluster=1")
    checkbox = page.get_by_role("checkbox", name="Show labels")
    expect(checkbox).to_be_checked()
    page.get_by_role("link", name="Bokeh", exact=True).click()

    def expect_bokeh_labels(visible):
        page.wait_for_function(
            """visible => window.Bokeh?.documents.some(doc => {
                const labels = [...doc.all_models.values()].filter(
                    model => model.type === 'GlyphRenderer' && model.glyph.type === 'Text'
                );
                return visible ? labels.some(model =>
                    model.data_source.data[model.glyph.text.field].includes('Parent')
                ) : labels.length === 0;
            })""",
            arg=visible,
            timeout=30_000,
        )

    expect_bokeh_labels(True)
    page.wait_for_function(
        """() => window.Bokeh.documents.some(doc =>
            [...doc.all_models.values()].some(model =>
                model.type === 'Figure' && model.y_range.end === 1
            )
        )"""
    )
    checkbox.uncheck()
    expect(page).to_have_url(
        f"{live_server}/experiment/cluster/spectrogram?experiment=1&cluster=1&labels=false"
    )
    expect(checkbox).not_to_be_checked()
    expect_bokeh_labels(False)
    checkbox.check()
    expect(page).to_have_url(
        f"{live_server}/experiment/cluster/spectrogram?experiment=1&cluster=1&labels=true"
    )
    expect(checkbox).to_be_checked()
    expect_bokeh_labels(True)


@pytest.mark.parametrize("labels", [True, False])
def test_matplotlib_handles_zero_intensities(labels):
    figure = matplotlib_spectrogram(
        pd.DataFrame(
            {"atomic_mass": [100.0], "intensity": [0.0], "product_name": ["Parent"]}
        ),
        labels=labels,
    )
    assert not figure.axes[0].texts


def test_matplotlib_uses_upstream_layout(monkeypatch, tmp_path):
    from apitofsim.plotting import spectrogram

    original = spectrogram.relayout_labels
    calls = []

    def layout(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(spectrogram, "relayout_labels", layout)
    figure = matplotlib_spectrogram(
        pd.DataFrame(
            {
                "atomic_mass": [99.0, 100.0, 101.0],
                "intensity": [0.5, 0.5, 0.5],
                "product_name": ["Long product A", "Long product B", "Long product C"],
            }
        )
    )
    assert len(calls) == 1
    assert len(figure.axes[0].collections[-1].get_segments()) == 3
    assert any(text.get_position()[1] > 0.5 for text in figure.axes[0].texts)
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    canvas = FigureCanvasAgg(figure)
    canvas.draw()
    renderer = canvas.get_renderer()
    boxes = []
    for text in figure.axes[0].texts:
        x, y = text.get_transform().transform(text.get_position())
        rx, ry = (x + y) / sqrt(2), (y - x) / sqrt(2)
        width, height, _ = renderer.get_text_width_height_descent(
            text.get_text(), text.get_fontproperties(), ismath=False
        )
        box = (rx, ry, rx + width, ry + height)
        assert not any(
            box[0] < other[2]
            and box[2] > other[0]
            and box[1] < other[3]
            and box[3] > other[1]
            for other in boxes
        )
        boxes.append(box)
    figure.savefig(tmp_path / "matplotlib.png", bbox_inches="tight")


def test_bokeh_dense_labels_relayout(page, tmp_path):
    doc = Document()
    frame = pd.DataFrame(
        {
            "product_id": list(range(12)),
            "atomic_mass": [100 + i * 0.1 for i in range(12)],
            "intensity": [0.5 + 0.03 * (i % 3) for i in range(12)],
            "product_name": [f"Long product name {i}" for i in range(12)],
        }
    )
    plot = build_spectrogram(frame)
    doc.add_root(plot)
    path = tmp_path / "spectrogram.html"
    path.write_text(file_html(doc, INLINE, "Dense spectrogram"))
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(path.as_uri())
    check = r"""() => {
        const doc = Bokeh.documents[0];
        const source = doc.get_model_by_name('spectrogram_labels');
        const plot = [...doc.all_models.values()].find(m => m.type === 'Figure');
        if (!source || !(plot.inner_width > 0)) return false;
        const axis = Bokeh.index.roots[0].axis_views.find(a => a.dimension === 1);
        if (axis.rule_coords[1][1] !== 1 || Math.max(...axis.tick_coords.major[1]) !== 1 ||
            plot.y_range.end !== 1) return false;
        const d = source.data;
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.font = '10pt sans-serif';
        const boxes = [];
        for (let i = 0; i < d.x.length; i++) {
            if (!Number.isFinite(d.x[i] + d.y[i])) continue;
            const x = (d.x[i] - plot.x_range.start) * plot.inner_width /
                (plot.x_range.end - plot.x_range.start);
            const y = (d.y[i] - plot.y_range.start) * plot.inner_height /
                (plot.y_range.end - plot.y_range.start);
            const metrics = ctx.measureText(d.text[i]);
            const rx = (x + y) * Math.SQRT1_2;
            const ry = (y - x) * Math.SQRT1_2;
            const box = [rx, ry, rx + metrics.width,
                ry + metrics.actualBoundingBoxAscent + metrics.actualBoundingBoxDescent];
            if (boxes.some(b => box[0] < b[2] && box[2] > b[0] &&
                box[1] < b[3] && box[3] > b[1])) return false;
            const textRight = (box[2] - box[1]) * Math.SQRT1_2;
            const textTop = (box[2] + box[3]) * Math.SQRT1_2;
            if (textRight > plot.inner_width || textTop > plot.inner_height + plot.min_border_top ||
                (box[0] - box[3]) * Math.SQRT1_2 < 0 || y < 0) return false;
            boxes.push(box);
        }
        return boxes.length === 12 &&
            doc.get_model_by_name('spectrogram_label_leaders').data.xs.length === 12;
    }"""
    page.wait_for_function(check)
    assert page.evaluate("Bokeh.index.roots[0].model.min_border_top > 5")
    page.evaluate("""() => {
        const plot = Bokeh.index.roots[0].model;
        plot.width = 920;
        plot.height = 650;
    }""")
    page.wait_for_function("Bokeh.index.roots[0].model.inner_width > 800")
    page.wait_for_function(check)
    page.evaluate(
        "Bokeh.index.roots[0].model.toolbar.tools.find(t => t.type === 'SaveTool').filename = 'spectrum'"
    )
    with page.expect_download(timeout=5000) as download:
        page.locator(".bk-tool-icon-save").click(timeout=5000)
    assert download.value.suggested_filename == "spectrum.png"
    page.locator(".bk-tool-icon-fullscreen").click(timeout=5000)
    page.wait_for_function("document.fullscreenElement !== null")
    page.wait_for_function(check)
    page.evaluate("document.exitFullscreen()")
    page.wait_for_function(check)
    page.screenshot(path=str(tmp_path / "spectrogram.png"), full_page=True)
    assert errors == []


def test_standalone_linked_selection(page, live_server):
    errors, sockets = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("websocket", lambda socket: sockets.append(socket.url))
    page.goto(f"{live_server}/experiment/cluster/spectrogram?experiment=1&cluster=1")
    page.get_by_role("link", name="Bokeh", exact=True).click()
    plot = page.locator("api-spectrogram")
    expect(plot.locator(".bk-Canvas")).to_be_visible()
    page.wait_for_function("""() => {
        const view = Bokeh.index.roots[0];
        return view?.frame.bbox.width > 0;
    }""")
    # The viewer has no linked controls. Its peaks must stay passive.
    point = page.evaluate("""() => {
        const view = Bokeh.index.roots[0];
        const box = view.canvas_view.el.getBoundingClientRect();
        return [box.x + view.frame.x_scale.compute(40), box.y + view.frame.y_scale.compute(0.2)];
    }""")
    page.mouse.move(*point)
    page.mouse.click(*point)
    assert plot.evaluate("el => el.activeCluster == null && el.selectedCluster == null")
    expect(plot.locator(".peak-marker")).to_have_count(0)
    # Mount the same figure as an explicitly linked embed.
    plot.evaluate("""el => {
        const linked = el.cloneNode(true);
        linked.setAttribute('linked', '');
        el.replaceWith(linked);
    }""")
    expect(plot.locator(".bk-Canvas")).to_be_visible()
    plot.evaluate("""el => {
        window.events = [];
        for (const type of ['cluster-hover', 'cluster-leave', 'cluster-select'])
            el.addEventListener(type, e => events.push([type, e.detail.clusterId]));
        window.figure = Bokeh.index.roots[0];
        window.source = name => figure.model.document.get_model_by_name('spectrogram_' + name);
        el.selectedCluster = 1;
    }""")
    page.wait_for_function("source('selected').data.mass[0] === 100")
    x, y = page.evaluate("""() => {
        const box = figure.canvas_view.el.getBoundingClientRect();
        return [box.left + figure.frame.x_scale.compute(40) + 4,
                box.top + figure.frame.y_scale.compute(0.2)];
    }""")
    page.mouse.move(x, y)
    page.wait_for_function("source('active').data.mass[0] === 40", timeout=3000)
    cursor = "getComputedStyle(figure.canvas_view.events_el).cursor"
    assert page.evaluate(cursor) == "pointer"
    page.mouse.click(x, y)
    page.wait_for_function("source('selected').data.mass[0] === 40", timeout=3000)
    page.mouse.move(x + 25, y)
    page.wait_for_function("source('active').data.mass.length === 0", timeout=3000)
    assert page.evaluate(cursor) != "pointer"
    page.mouse.move(0, 0)
    assert page.evaluate("events") == [
        ["cluster-hover", 2],
        ["cluster-select", 2],
        ["cluster-leave", None],
    ]
    plot.evaluate("""el => {
        el.peaks = [{clusterId: 2, mass: 45, intensity: 1, text: 'Updated'}];
    }""")
    page.wait_for_function("source('selected').data.mass[0] === 45")
    assert page.evaluate("figure === Bokeh.index.roots[0]")
    assert page.evaluate("source('labels').data.text") == ["Updated"]
    plot.evaluate("""el => {
        el.peaks = [2, 4].map(clusterId => ({clusterId, mass: 40, intensity: 1}));
    }""")
    page.wait_for_function("source('labels').data.x.every(Number.isFinite)")
    page.mouse.click(x, y)
    page.wait_for_function("source('selected').data.mass[0] === 40")
    expect(plot).to_have_js_property("selectedCluster", 4)
    plot.evaluate("el => el.remove()")
    assert page.evaluate("Bokeh.documents.length") == 0
    assert not any("/bokeh/" in url for url in sockets)
    assert not errors


def test_hypothetical_spectrum_without_server(page):
    df = pd.DataFrame(dict(product_id=[5, 8], atomic_mass=[20, 50], intensity=[1, 1]))
    item = spectrogram_json(build_spectrogram(df, max_mass=120, labels=False))
    page.set_content(
        f'<api-spectrogram style="display:block;width:360px">'
        f'<script type="application/json">{item}</script></api-spectrogram>'
    )
    page.add_script_tag(content=INLINE.js_raw[0])
    page.add_script_tag(
        content=(
            files("apitofresview") / "static/components/api-spectrogram.js"
        ).read_text()
    )
    plot = page.locator("api-spectrogram")
    expect(plot.locator(".bk-Canvas")).to_be_visible()
    plot.evaluate("el => el.setAttribute('active-cluster', '8')")
    page.wait_for_function("""() =>
        Bokeh.documents[0].get_model_by_name('spectrogram_active').data.mass[0] === 50
    """)
    assert page.evaluate("Bokeh.index.roots[0].model.x_range.end") == 120
    assert plot.evaluate("el => el.scrollWidth <= el.clientWidth")
    # Both ranges end on ticks. Only the interior grid lines should be drawn.
    assert page.evaluate("""() => {
        const plot = Bokeh.index.roots[0].model;
        const grids = plot.center.filter(model => model.type === 'Grid');
        return grids.length === 2 && grids.every(grid => {
            const lines = Bokeh.index.find_one(grid).grid_coords("major")[grid.dimension];
            const range = grid.dimension === 0 ? plot.x_range : plot.y_range;
            return lines.length > 0 && lines.every(([v]) => v > range.start && v < range.end);
        });
    }""")
    plot.evaluate("el => el.peaks = [{clusterId: 5, mass: 20, intensity: 1}]")
    page.wait_for_function("""() =>
        Bokeh.documents[0].get_model_by_name('spectrogram_active').data.mass.length === 0
    """)


def test_server_adapter_for_embedded_viewers(browser_database):
    from types import SimpleNamespace

    from apitofsim.workflow.db import ExperimentDatabase
    from apitofresview.webapp import spectrogram_bokeh

    doc = Document()
    request = SimpleNamespace(arguments={"experiment": [b"1"], "cluster": [b"1"]})
    adapter = SimpleNamespace(
        session_context=SimpleNamespace(request=request), add_root=doc.add_root
    )
    with ExperimentDatabase(browser_database, readonly=True) as db:
        spectrogram_bokeh(db, adapter, structure_names=True)
    data = doc.get_model_by_name("spectrogram_peaks").data
    assert dict(
        zip(data["cluster_id"], data["intensity"], strict=True)
    ) == pytest.approx({1: 0.6, 2: 0.4})


@pytest.mark.parametrize("touch", [False, True])
def test_hover_labels(browser, touch):
    from apitofresview.cluster_labels import constituent_label

    df = pd.DataFrame(
        dict(product_id=[5, 8], atomic_mass=[20, 118], intensity=[1, 0.3])
    )
    structures = {
        5: constituent_label("Water", "Water", [dict(charge=0, count=1, formula="H2O")])
    }
    item = spectrogram_json(
        build_spectrogram(
            df, labels="hover", structures=structures, max_mass=120, marker_toggle=True
        )
    )
    page = browser.new_page(has_touch=touch)
    page.set_content(
        f'<api-spectrogram linked style="display:block;width:360px">'
        f'<script type="application/json">{item}</script></api-spectrogram>'
    )
    page.add_script_tag(content=INLINE.js_raw[0])
    for name in ("molecule-pill", "api-spectrogram"):
        page.add_script_tag(
            content=(
                files("apitofresview") / f"static/components/{name}.js"
            ).read_text()
        )
    plot = page.locator("api-spectrogram")
    expect(plot.locator(".bk-Canvas")).to_be_visible()
    tip = plot.get_by_role("tooltip")
    expect(tip).to_be_hidden()
    page.wait_for_function("Bokeh.index.roots[0]?.frame.bbox.width > 0")
    x, y = page.evaluate("""() => {
        const view = Bokeh.index.roots[0];
        const box = view.canvas_view.el.getBoundingClientRect();
        return [box.x + view.frame.x_scale.compute(20), box.y + view.frame.y_scale.compute(0.5)];
    }""")
    if touch:
        page.touchscreen.tap(x, y)
    else:
        page.mouse.move(x, y)
    marker = plot.locator(".peak-marker")
    expect(marker).to_have_count(1)
    expect(marker).to_have_css("background-color", "rgb(234, 88, 12)")
    expect(tip.locator("molecule-pill")).to_have_text("H₂O")
    expect(tip).to_be_visible()
    assert tip.bounding_box()["y"] >= plot.bounding_box()["y"]
    if touch:
        page.touchscreen.tap(x + 40, y)
    else:
        page.mouse.move(x + 40, y)
    expect(tip).to_be_hidden()
    plot.evaluate("""el => {
        el.peaks = [{clusterId:8, mass:118, intensity:0.3, text:'<b>safe</b>'}];
        el.activeCluster = 8;
    }""")
    expect(tip).to_have_text("<b>safe</b>")
    assert tip.bounding_box()["x"] + tip.bounding_box()["width"] <= page.evaluate(
        "Bokeh.index.roots[0].canvas_view.el.getBoundingClientRect().left + Bokeh.index.roots[0].frame.bbox.right"
    )
    assert plot.evaluate("el => el.scrollWidth <= el.clientWidth")
    assert page.evaluate("Bokeh.index.roots[0].model.x_range.end") == 120
    if not touch:
        # The hit area extends above the marker even for a subpixel peak.
        plot.evaluate("""el => {
            el.activeCluster = null;
            el.peaks = [{clusterId: 9, mass: 20, intensity: 0.001},
                        {clusterId: 10, mass: 60, intensity: 0}];
        }""")
        expect(marker).to_have_count(1)
        expect(marker).to_have_css("border-color", "rgb(0, 0, 0)")
        expect(marker).to_have_css("background-color", "rgb(255, 255, 255)")
        bounds = marker.bounding_box()
        assert bounds["width"] == bounds["height"] == 5
        baseline = page.evaluate("""() => {
            const view = Bokeh.index.roots[0];
            return view.canvas_view.el.getBoundingClientRect().top + view.frame.y_scale.compute(0);
        }""")
        assert bounds["y"] + 2.5 == pytest.approx(baseline, abs=0.5)
        page.mouse.move(x, baseline - 9)
        expect(marker).to_have_css("background-color", "rgb(234, 88, 12)")
        page.mouse.click(x, baseline - 9)
        expect(plot).to_have_js_property("selectedCluster", 9)
        page.mouse.move(0, 0)
        expect(marker).to_have_css("background-color", "rgb(29, 78, 216)")
        toggle = plot.get_by_title("Toggle markers for small peaks")
        toggle.click()
        expect(marker).to_have_count(0)
        plot.evaluate("el => el.selectedCluster = null")
        page.mouse.click(x, baseline - 9)
        expect(plot).to_have_js_property("selectedCluster", 9)
        expect(marker).to_have_count(0)
        page.mouse.move(0, 0)
        toggle.press("Enter")
        expect(marker).to_have_css("background-color", "rgb(29, 78, 216)")
    plot.evaluate("el => el.peaks = []")
    expect(plot.locator(".peak-marker")).to_have_count(0)
    expect(tip).to_be_hidden()
    page.close()
