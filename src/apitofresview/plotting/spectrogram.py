"""Spectrogram labels using apitofsim's right-to-left placement strategy."""

from base64 import b64encode
from importlib.resources import files
from math import pi


def matplotlib_spectrogram(df, *, labels=True, scale=None):
    import holoviews
    from apitofsim.plotting.spectrogram import basic_spectrogram, relayout_labels

    holoviews.extension("matplotlib")
    plot = basic_spectrogram(df, scale=scale)
    peaks = df[df["intensity"] > 0]
    fig_inches, aspect = (6, 3), 2
    xlim = (0, max(1, float(df["atomic_mass"].max()) * 1.1))
    ylim = (0, max(1.05, float(df["intensity"].max()) * 1.05))

    # Upstream measures artists before HoloViews finalizes the overlay ranges.
    # Initialize both draft and final axes identically before those hooks run.
    def fix_limits(rendered, element):
        rendered.handles["axis"].set(xlim=xlim, ylim=ylim)

    plot = plot.opts(xlim=xlim, ylim=ylim, initial_hooks=[fix_limits])
    if labels and not peaks.empty:
        names = holoviews.Labels(
            (
                peaks["atomic_mass"],
                peaks["intensity"],
                peaks.get("product_label", peaks["product_name"]),
            ),
            plot.kdims + plot.vdims,
            "Product",
        ).opts(xlim=xlim, ylim=ylim, initial_hooks=[fix_limits])
        hook = relayout_labels(plot, names, fig_inches, aspect)
        plot *= names.opts(color="black", size=10, rotation=45, hooks=[hook])
    return holoviews.render(
        plot.opts(fig_inches=fig_inches, aspect=aspect, show_frame=False)
    )


def bokeh_labels(figure, df, structures=None, *, peak_source=None):
    from bokeh.core.properties import value
    from bokeh.events import DocumentReady
    from bokeh.models import ColumnDataSource, CustomJS

    peaks = df[df["intensity"] > 0]
    name = next(
        key for key in ("product_label", "product_name", "product_id") if key in peaks
    )
    source = ColumnDataSource(
        dict(
            cluster_id=peaks.product_id.tolist(),
            mass=peaks["atomic_mass"].tolist(),
            intensity=peaks["intensity"].tolist(),
            text=peaks[name].astype(str).tolist(),
            html=[
                structures[i].label_html if i in structures else ""
                for i in peaks.product_id
            ]
            if structures
            else [""] * len(peaks),
            x=[float("nan")] * len(peaks),
            y=[float("nan")] * len(peaks),
        ),
        name="spectrogram_labels",
    )
    leaders = ColumnDataSource(dict(xs=[], ys=[]), name="spectrogram_label_leaders")
    figure.multi_line(
        xs="xs",
        ys="ys",
        source=leaders,
        line_color="gray",
        line_width=0.5,
        line_dash="dashed",
        level="annotation",
    )
    # Annotations can extend into the reserved space above intensity 1.
    figure.text(
        x="x",
        y="y",
        text="text",
        source=source,
        angle=pi / 4,
        text_align="left",
        text_baseline="bottom",
        text_font_size="10pt",
        text_font=value("sans-serif"),
        text_color="black",
        level="annotation",
    )
    callback = CustomJS(
        args=dict(
            plot=figure,
            source=source,
            leaders=leaders,
            initialRight=figure.x_range.end,
        ),
        code=(files("apitofresview.plotting") / "spectrogram_labels.js").read_text(),
    )
    if peak_source is not None:
        peak_source.js_on_change("data", callback)
    figure.js_on_event(DocumentReady, callback)
    for name in ("inner_width", "inner_height"):
        figure.js_on_change(name, callback)


def build_spectrogram(
    df, *, labels=True, structures=None, scale=None, max_mass=None, marker_toggle=False
):
    """Build a standalone figure from product_id, atomic_mass and intensity columns.

    Pass scale="sum" for relative intensities, or leave values unchanged for
    hypothetical peaks. Labels can be "always" (True), "never" (False), or
    "hover" for responsive standalone plots with transient labels.
    """
    from bokeh.models import ColumnDataSource, CustomAction, Range1d, SaveTool
    from bokeh.plotting import figure
    from workingtitle.bokeh.workspace import prepare_toolbar

    if isinstance(labels, bool):
        labels = "always" if labels else "never"
    if labels not in ("always", "hover", "never"):
        raise ValueError(f"Unknown label mode: {labels}")
    if scale not in (None, "sum"):
        raise ValueError(f"Unknown spectrogram scale: {scale}")
    if scale == "sum" and (total := df.intensity.sum()) > 0:
        df = df.assign(intensity=df.intensity / total)
    right = max_mass or max(1, df.atomic_mass.max() * 1.1)
    top = max(1, df.intensity.max())
    plot = figure(
        width=600,
        height=300,
        sizing_mode="fixed" if labels == "always" else "stretch_width",
        x_range=Range1d(0, right),
        y_range=Range1d(0, top),
        outline_line_color=None,
        x_axis_label="m/z",
        y_axis_label="Intensity",
        tools=[],
    )
    prepare_toolbar(plot)
    if marker_toggle:
        icon = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" stroke="#64696e"><path d="M8 6v9"/><circle cx="8" cy="4" r="2"/></svg>'
        plot.add_tools(
            CustomAction(
                name="spectrogram_markers",
                description="Toggle markers for small peaks",
                icon="data:image/svg+xml;base64," + b64encode(icon).decode(),
                active=True,
                active_callback="auto",
            )
        )
    plot.add_tools(SaveTool())
    peaks = ColumnDataSource(
        dict(
            cluster_id=df.product_id.tolist(),
            mass=df.atomic_mass.tolist(),
            intensity=df.intensity.tolist(),
        ),
        name="spectrogram_peaks",
    )
    plot.segment(
        "mass", 0, "mass", "intensity", source=peaks, line_width=1, line_color="black"
    )
    for name, color in (("selected", "#1d4ed8"), ("active", "#ea580c")):
        overlay = ColumnDataSource(
            dict(mass=[], intensity=[]), name=f"spectrogram_{name}"
        )
        plot.segment(
            "mass",
            0,
            "mass",
            "intensity",
            source=overlay,
            line_width=2,
            line_color=color,
        )
    if labels == "always":
        bokeh_labels(plot, df, structures, peak_source=peaks)
    elif labels == "hover":
        # Keep the trusted static labels separate from replaceable peak data.
        peaks.tags = [
            "hover",
            [[int(i), label.html] for i, label in (structures or {}).items()],
        ]
        peaks.data["text"] = (
            df.get("product_label", df.get("product_name", df.product_id))
            .astype(str)
            .tolist()
        )
    return plot


def spectrogram_json(figure):
    """Serialize for an api-spectrogram application/json script in Jinja."""
    from bokeh.embed import json_item
    from jinja2.utils import htmlsafe_json_dumps

    # Bokeh references require insertion order. Jinja's tojson sorts keys.
    return htmlsafe_json_dumps(json_item(figure))
