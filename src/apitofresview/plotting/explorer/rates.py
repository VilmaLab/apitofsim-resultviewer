"""Read-only rate inputs and selection-linked Bokeh views for one session."""

from functools import cached_property
from html import escape

import numpy as np
import polars as pl
from apitofsim import collision_profile, skimmer
from apitofsim.api import ApiTofRateConstantOverflow, internal_energy
from bokeh.layouts import column
from bokeh.models import (
    BasicTickFormatter,
    BasicTicker,
    ColumnDataSource,
    CustomJS,
    Div,
    FixedTicker,
    InlineStyleSheet,
    Label,
    Legend,
    LegendItem,
    LinearAxis,
    LinearScale,
    NoOverlap,
    Range1d,
    Span,
)
from bokeh.plotting import figure

from workingtitle.bokeh.browser import ON_PLOT_FRAME
from workingtitle.bokeh.workspace import prepare_toolbar

from workingtitle.bokeh.ranges import update_reset_range
from workingtitle.bokeh.widgets import enabled
from .data import energy_histograms
from .layout import position_events
from .plot import COLORS, PATHWAY_COLORS


def message(text):
    return Div(text=f"<p>{escape(text)}</p>", sizing_mode="stretch_width")


def rate_range(values, logarithmic):
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values) & (values > 0 if logarithmic else values >= 0)]
    if not len(values):
        return Range1d(1, 10) if logarithmic else Range1d(0, 1)
    lo, hi = float(values.min()), float(values.max())
    if logarithmic:
        return Range1d(lo / 1.2, hi * 1.2)
    return Range1d(0, hi * 1.05 if hi else 1)


def rate_legend(chart):
    legend = Legend(
        name="rate_legend",
        location="bottom_right",
        stylesheets=[
            InlineStyleSheet(
                css="""
            :host {
                width: max-content;
                max-width: calc(100% - 12px);
                max-height: calc(100% - 12px);
                transform-origin: bottom right;
                overflow: hidden;
            }
            :host(:not([data-fit])) { visibility: hidden; }
            :host([aria-expanded="false"]) {
                transform: translate(-100%, -100%) scale(0.35) !important;
                cursor: zoom-in;
            }
            :host([aria-expanded="true"]) { overflow: auto; cursor: zoom-out; }
            :host([aria-expanded]) * { cursor: inherit; }
        """
            )
        ],
        label_text_font_size="12px",
        label_text_font="sans-serif",
        label_height=16,
        glyph_height=16,
        glyph_width=20,
        spacing=2,
        padding=5,
        margin=6,
        background_fill_alpha=0.8,
    )
    chart.add_layout(legend)
    fit = CustomJS(
        args=dict(plot=chart, legend=legend),
        code=ON_PLOT_FRAME
        + """
        onPlotFrame(legend, "fitLegend", () => plot, (view, frame) => {
            const el = view.views.find_one(legend)?.el
            if (!el || !legend.items.length) return
            const width = el.scrollWidth + 2 * legend.margin
            const height = el.scrollHeight + 2 * legend.margin
            const fits = width <= frame.width && height <= frame.height &&
                width * height <= frame.width * frame.height / 4
            el.dataset.fit = String(fits)
            if (fits) {
                for (const attr of ["aria-expanded", "role", "tabindex", "aria-label"]) el.removeAttribute(attr)
                return
            }
            if (el.hasAttribute("aria-expanded")) return
            el.setAttribute("role", "button")
            el.setAttribute("aria-label", "Pathway legend")
            el.setAttribute("aria-expanded", "false")
            el.tabIndex = 0
            el.onclick = () => {
                if (el.hasAttribute("aria-expanded"))
                    el.setAttribute("aria-expanded", String(el.getAttribute("aria-expanded") !== "true"))
            }
            el.onkeydown = event => {
                if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault()
                    el.click()
                }
            }
        })
    """,
    )
    chart.js_on_change("inner_width", fit)
    chart.js_on_change("inner_height", fit)
    legend.js_on_change("items", fit)
    return legend


def readout_label(name, color="#111827"):
    return Label(
        x=0,
        y=0,
        text_font_size="9pt",
        text_color=color,
        background_fill_color="white",
        background_fill_alpha=0.85,
        visible=False,
        name=name,
    )


def place_readout(label, chart, x, y, logarithmic, offset=0):
    right = x > (chart.x_range.start + chart.x_range.end) / 2
    bounds = chart.y_range
    middle = (
        np.sqrt(bounds.start * bounds.end)
        if logarithmic
        else (bounds.start + bounds.end) / 2
    )
    above = y > middle
    label.update(
        x=x,
        y=y,
        text=f"{y:.4g} s⁻¹",
        visible=True,
        text_align="right" if right else "left",
        x_offset=-6 if right else 6,
        y_offset=-(6 + offset) if above else 6 + offset,
        text_baseline="top" if above else "bottom",
    )


class RateViews:
    def __init__(
        self,
        db,
        run,
        cluster,
        pathways,
        realizations,
        events,
        colors,
        ui,
        *,
        tree=None,
    ):
        self.db, self.run, self.cluster, self.ui = db, run, cluster, ui
        self.tree = tree
        self.names = dict(pathways.select("pathway_id", "pathway").iter_rows())
        self.observed = set(
            events.filter(pl.col("type") == "fragmentation")["pathway_id"].drop_nulls()
        )
        self.results = realizations["experiment_result_id"].unique().sort().to_list()
        self.single_results = {}
        if "rate_result_id" in pathways.columns:
            self.single_results = dict(
                pathways.filter(pl.col("simulated"))
                .select("pathway_id", "rate_result_id")
                .iter_rows()
            )
        self.custom = None
        self.colors = colors
        self.profile_cache = {}
        self.signature = None
        self.panels = {}
        self.active_panels = {}
        self.routes = (
            {
                key: route or tree.species[cluster]
                for key, route in tree.node_routes.items()
                if key[0] in self.results
            }
            if tree
            else {}
        )
        self.current_cluster = cluster
        self.collision_context = None
        self.profile = None
        self.profile_error = None
        self.collision = column(Div(), sizing_mode="stretch_width", visible=False)
        self.collision_source = None
        self.collision_chart_key = None
        self.collision_key = None
        self.collision_values = None
        self.mapped_regions = None
        self.collision_plot = None
        self.collision_notice = message("")
        self.event = None

    @cached_property
    def curves(self):
        curves, simulated = {}, set()
        self.groups = {
            key: {pid for _, pid, _ in self.tree.outgoing.get(key, ())}
            for key in self.routes
        }
        self.errors = []
        parents = (
            dict.fromkeys(
                self.tree.nodes[key] for key, ids in self.groups.items() if ids
            )
            if self.tree
            else [self.cluster]
        )
        for parent in parents:
            try:
                outgoing, enabled_ids = self.load_curves(parent)
            except (ValueError, RuntimeError, AttributeError) as exc:
                self.errors.append(message(f"Rate curves unavailable: {exc}"))
                continue
            curves.update(outgoing)
            simulated.update(enabled_ids)
            if self.tree:
                for key, ids in self.groups.items():
                    if self.tree.nodes[key] == parent:
                        ids.update(outgoing.keys() - enabled_ids)
        return curves, simulated

    @cached_property
    def energies(self):
        data = energy_histograms(self.db, self.run, self.cluster, tree=bool(self.tree))
        return data if self.tree and data else {None: data}

    def load_curves(self, parent):
        results = self.results
        if self.tree:
            results = sorted(
                {
                    r
                    for (r, _), cluster in self.tree.nodes.items()
                    if cluster == parent and r in self.results
                }
            )
        elif self.single_results:
            results = list(self.single_results.values())
        curves = {}
        simulated = set()
        # Read all outgoing curves once. Each independent simulation can
        # override its own pathway's bonding energy, even with no histories.
        for index, result in enumerate(results or [None]):
            for curve in self.db.pathway_rate_curves(
                self.run, parent, result_id=result, all_pathways=index == 0
            ):
                if curve.participating:
                    simulated.add(curve.pathway_id)
                    curves[curve.pathway_id] = curve
                else:
                    curves.setdefault(curve.pathway_id, curve)
        if self.tree:
            simulated = {
                pid
                for (r, _), (node, pid, _) in self.tree.transitions.items()
                if self.tree.nodes[r, node] == parent
            }
        for pid in curves.keys() - self.names.keys():
            self.names[pid] = f"Pathway {pid}"
        return curves, simulated

    def pathway_color(self, pid):
        # Only curves absent from the pathway report lack a shared color.
        return self.colors.get(
            self.names[pid], PATHWAY_COLORS[pid % len(PATHWAY_COLORS)]
        )

    def select_pathways(self, cluster, ids):
        if cluster == self.cluster:
            self.custom = set(ids)
            self.update_pathways()

    def update_pathways(self):
        ui = self.ui
        ui.rate_plots.visible = enabled(ui.show_rates)
        if not ui.rate_plots.visible:
            ui.rate_count.visible = False
            return
        curves, simulated = self.curves
        selected = (simulated if self.custom is None else self.custom) & curves.keys()
        ui.rate_count.visible = bool(curves)
        faceted = self.tree and enabled(ui.rate_facets)
        signature = (frozenset(selected), enabled(ui.log_rates), bool(faceted))
        if signature != self.signature:
            self.signature = signature
            ui.rate_count.label = f"{len(selected)}/{len(curves)} pathways selected"
            ui.rate_count.tags = [
                self.cluster,
                [
                    dict(
                        id=pid,
                        name=self.names[pid],
                        color=self.pathway_color(pid),
                        observed=pid in self.observed,
                        simulated=pid in simulated,
                        selected=pid in selected,
                    )
                    for pid in curves
                ],
                [
                    (self.routes[key], sorted(ids & curves.keys()))
                    for key, ids in self.groups.items()
                    if ids & curves.keys()
                ],
            ]
            previous = self.active_panels
            self.active_panels = {}
            children = []
            for key, ids in (self.groups if faceted else {None: selected}).items():
                visible = [
                    curve
                    for pid, curve in curves.items()
                    if pid in selected and pid in ids
                ]
                if not visible and (not self.tree or self.energies.get(key) is None):
                    continue
                if key not in self.panels:
                    self.panels[key] = RatePanel(
                        self, self.energies.get(key), self.routes.get(key)
                    )
                panel = self.active_panels[key] = self.panels[key]
                # A remounted Bokeh legend needs fresh items to measure its new frame.
                if key not in previous:
                    panel.signature = None
                children.extend(panel.build_rates(visible))
            ui.rate_plots.children = children + self.errors or [
                message("No rate pathways to display.")
            ]
        for panel in self.active_panels.values():
            panel.update_energy_selection(self.event)
        self.update_rate_annotations()

    def update_rate_annotations(self):
        if not enabled(self.ui.show_rates):
            return
        event = self.event
        for key, panel in self.active_panels.items():
            matches = event and key == (
                event.get("result_id"),
                event.get("particle_index"),
            )
            panel.update_rate_annotations(event if key is None or matches else None)

    def update(self, event, *, refit_collision=False):
        self.event = event
        current = (
            event.get("current_cluster_id")
            if event and "current_cluster_id" in event
            else self.cluster
        )
        if current != self.current_cluster:
            self.current_cluster = current
            self.profile = self.profile_error = None
            self.collision_key = None
            if self.collision_context is not None:
                self.configure_collision(*self.collision_context)
        self.update_collision(refit=refit_collision)
        self.update_pathways()

    def configure_collision(self, mapped_regions, shared_x, spatial):
        self.collision_context = (mapped_regions, shared_x, spatial)
        self.collision.visible = spatial and enabled(self.ui.collision_rates)
        self.ui.collision_rates.disabled = not spatial
        if not self.collision.visible:
            return
        if self.current_cluster not in self.profile_cache:
            try:
                config, cluster = self.db.collision_profile_inputs(
                    run_id=self.run, cluster_id=self.current_cluster
                )
                profile = collision_profile(config, cluster, skimmer=skimmer(config))
                self.profile_cache[self.current_cluster] = (profile, None)
            except (ValueError, RuntimeError, AttributeError, KeyError) as exc:
                self.profile_cache[self.current_cluster] = (None, str(exc))
        self.profile, self.profile_error = self.profile_cache[self.current_cluster]
        if self.profile_error is not None:
            text = f"<p>Collision rates unavailable: {escape(self.profile_error)}</p>"
            self.collision_notice.update(text=text, visible=True)
            self.collision.children = [self.collision_notice]
            return
        if self.mapped_regions is None or not self.mapped_regions.equals(
            mapped_regions
        ):
            positions, mapped = [], []
            for lo, hi, left, right in mapped_regions.select(
                "physical_left", "physical_right", "left", "right"
            ).iter_rows():
                if hi <= lo:
                    continue
                z = np.linspace(lo, np.nextafter(hi, lo), 128)
                positions.extend(z)
                mapped.extend(left + (z - lo) * (right - left) / (hi - lo))
            self.positions = np.asarray(positions)
            self.mapped = mapped
            self.mapped_regions = mapped_regions
            self.collision_key = None
        self.shared_x = shared_x
        logarithmic = enabled(self.ui.log_rates)
        if self.collision_plot is None or self.collision_chart_key != logarithmic:
            self.collision_chart_key = logarithmic
            self.build_collision()
        else:
            self.collision_plot.x_range = shared_x
        self.collision.children = [self.collision_plot, self.collision_notice]

    def build_collision(self):
        logarithmic = enabled(self.ui.log_rates)
        self.collision_source = ColumnDataSource(
            data=dict(x=[], rate=[]), name="collision_rates_source"
        )
        self.collision_plot = figure(
            name="collision_rates",
            height=170,
            sizing_mode="stretch_width",
            x_range=self.shared_x,
            y_axis_label="Gas collision rate (s⁻¹)",
            y_range=rate_range([], logarithmic),
            y_axis_type="log" if logarithmic else "linear",
            tools="pan,wheel_zoom,reset,save",
        )
        self.collision_plot.line(
            "x",
            "rate",
            source=self.collision_source,
            color=COLORS["collision"],
            line_width=2,
        )
        self.collision_plot.xaxis.visible = False
        self.collision_plot.yaxis.formatter = BasicTickFormatter(precision=1)
        self.collision_plot.yaxis.major_label_text_font_size = "10px"
        self.collision_plot.yaxis.axis_label_text_font_size = "12px"
        self.collision_plot.yaxis.major_label_standoff = 3
        self.velocity_label = Label(
            x=8,
            y=8,
            x_units="screen",
            y_units="screen",
            text_font_size="9pt",
            background_fill_color="white",
            background_fill_alpha=0.85,
            name="collision_velocity",
        )
        self.collision_plot.add_layout(self.velocity_label)
        self.collision_marker = Span(
            dimension="height",
            line_color="#111827",
            line_width=1,
            visible=False,
            name="collision_event_marker",
        )
        self.collision_readout = readout_label("collision_event_readout")
        self.collision_plot.add_layout(self.collision_marker)
        self.collision_plot.add_layout(self.collision_readout)
        prepare_toolbar(self.collision_plot)
        self.collision_key = None

    def update_collision(self, *, refit=False):
        if (
            not self.collision.visible
            or self.profile is None
            or self.collision_source is None
        ):
            return
        velocity = self.event.get("velocity") if self.event else dict(x=0, y=0, z=0)
        vector = (
            tuple(velocity.get(axis) for axis in "xyz") if velocity is not None else ()
        )
        logarithmic = enabled(self.ui.log_rates)
        z = self.event.get("z") if self.event else None
        key = (vector, z, logarithmic)
        if key != self.collision_key:
            self.collision_key = key
            self.collision_values = self.sample_collision(vector, logarithmic)
        if refit and len(self.collision_source.data["rate"]):
            bounds = self.collision_plot.y_range
            bounds.start, bounds.end = bounds.reset_start, bounds.reset_end
        self.collision_marker.visible = self.collision_values is not None
        if self.collision_values is not None:
            x, rate = self.collision_values
            self.collision_marker.location = x
        if (
            self.collision_values is not None
            and np.isfinite(rate)
            and enabled(self.ui.show_readoffs)
        ):
            place_readout(
                self.collision_readout, self.collision_plot, x, rate, logarithmic
            )
        else:
            self.collision_readout.visible = False
        self.collision_notice.visible = bool(self.collision_notice.text) or enabled(
            self.ui.fate_facets
        )

    def sample_collision(self, vector, logarithmic):
        try:
            if len(vector) != 3 or any(value is None for value in vector):
                raise ValueError("Selected event has no velocity")
            positions, mapped, index = self.collision_positions()
            rates = np.asarray(
                self.profile.frequency(positions, list(vector), quantities_strict=False)
                .to("1/s")
                .magnitude,
                dtype=float,
            ).copy()
            valid = np.isfinite(rates) & (rates > 0 if logarithmic else rates >= 0)
            rates[~valid] = np.nan
            self.collision_source.data = dict(x=mapped, rate=rates)
            bounds = rate_range(rates, logarithmic)
            update_reset_range(self.collision_plot.y_range, bounds.start, bounds.end)
            self.velocity_label.text = f"v = {np.linalg.norm(vector):.6g} m/s"
            self.collision_notice.text = (
                ""
                if valid.any()
                else "No positive collision rates."
                if logarithmic
                else "No collision rates."
            )
            return (mapped[index], rates[index]) if index is not None else None
        except (ValueError, RuntimeError) as exc:
            self.collision_source.data = dict(x=[], rate=[])
            self.velocity_label.text = "v unavailable"
            self.collision_notice.text = (
                f"Collision rates unavailable: {escape(str(exc))}"
            )
            return None

    def collision_positions(self):
        """Include the selected physical position in the plotted profile and readout."""
        z = self.event.get("z") if self.event else None
        if (
            z is None
            or not np.isfinite(z)
            or not 0 <= z <= self.mapped_regions["physical_right"][-1]
        ):
            return self.positions, self.mapped, None
        index = int(np.searchsorted(self.positions, z))
        if index < len(self.positions) and self.positions[index] == z:
            return self.positions, self.mapped, index
        x = position_events(
            pl.DataFrame(dict(z=[z], t=[0.0], type=["collision"])),
            self.mapped_regions,
            self.ui.mode.value,
            own_zones=False,
        )["position"][0]
        return (
            np.insert(self.positions, index, z),
            np.insert(self.mapped, index, x),
            index,
        )


class RatePanel:
    """One pooled plot or one execution node, retained across selection changes."""

    def __init__(self, rates, energies, route):
        self.rates = rates
        self.ui = rates.ui
        self.energies = energies
        self.title = f"Fragmentation rate · {route}" if route else "Fragmentation rate"
        self.chart = self.energy_range = self.signature = None

    def update_rate_annotations(self, event):
        energy = internal_energy(
            event.get("rot_energy") if event else None,
            event.get("vibrational_energy") if event else None,
        )
        value = None if energy is None else float(energy.to("J").magnitude)
        self.marker.visible = value is not None and np.isfinite(value)
        if self.marker.visible:
            self.marker.location = value
            # Extend rather than reset the user's energy zoom on selection.
            padding = (self.energy_range.end - self.energy_range.start) * 0.03
            if value <= self.energy_range.start:
                self.energy_range.start = value - padding
            if value >= self.energy_range.end:
                self.energy_range.end = value + padding
        placed = {}
        show = enabled(self.ui.show_readoffs) and self.marker.visible
        chart = self.chart
        for curve, label in self.readouts:
            if not show:
                label.visible = False
                continue
            try:
                rate = float(
                    curve.rate_at(energy - curve.bonding_energy).to("1/s").magnitude
                )
            except ValueError, ApiTofRateConstantOverflow:
                rate = np.nan
            if (
                not np.isfinite(rate)
                or not chart.y_range.start <= rate <= chart.y_range.end
            ):
                label.visible = False
                continue
            # Stack equal-value readouts so coincident pathways remain readable.
            offset = placed.get(rate, 0)
            place_readout(label, chart, value, rate, enabled(self.ui.log_rates), offset)
            placed[rate] = offset + 14

    def add_energy_histograms(self, chart):
        data = self.energies
        if data is None:
            return []
        # Compare individual realizations on a fixed scale while letting the
        # pooled distribution fill the frame independently.
        for key, peak in (
            ("density", data.peak * 1.05),
            ("pooled_density", data.pooled.max()),
        ):
            chart.extra_y_ranges[key] = Range1d(0, peak)
            chart.extra_y_scales[key] = LinearScale()
        chart.add_layout(
            LinearAxis(
                y_range_name="density",
                axis_label="Probability density",
                ticker=FixedTicker(ticks=[]),
            ),
            "right",
        )
        bars = []
        for name, key, density, color, alpha in (
            ("all_energies", "pooled_density", data.pooled, "black", 0.09),
            (
                "selected_energies",
                "density",
                np.zeros_like(data.pooled),
                "#2563eb",
                0.22,
            ),
        ):
            bars.append(
                chart.quad(
                    name=name,
                    left=data.edges[:-1],
                    right=data.edges[1:],
                    bottom=0,
                    top=density,
                    fill_color=color,
                    fill_alpha=alpha,
                    line_color=None,
                    level="underlay",
                    y_range_name=key,
                )
            )
        self.energy_member = None
        return bars

    def update_energy_selection(self, event):
        if not self.histograms:
            return
        member = event["realization_id"] if event else None
        if member != self.energy_member:
            self.energy_member = member
            self.histograms[1].data_source.data["top"] = self.energies.density(member)

    def build_rates(self, curves):
        logarithmic = enabled(self.ui.log_rates)
        signature = logarithmic, tuple(curve.pathway_id for curve in curves)
        if self.signature == signature:
            return self.children
        self.signature = signature
        self.readouts = []
        xs, ys, minima = [], [], []
        for curve in curves:
            if curve.histogram is not None:
                xs.extend(self.internal_energies(curve))
                ys.extend(curve.histogram.y)
                positive = np.asarray(curve.histogram.y)
                positive = positive[np.isfinite(positive) & (positive > 0)]
                if len(positive):
                    minima.append(float(positive.min()))
        finite_x = np.asarray(xs, dtype=float)
        finite_x = finite_x[np.isfinite(finite_x)]
        maximum = float(finite_x.max()) if len(finite_x) else 1e-20
        minimum = min(0, float(finite_x.min())) if len(finite_x) else 0
        maximum = maximum if maximum > minimum else minimum + 1e-20
        if self.energies is not None:
            minimum = min(minimum, self.energies.edges[0])
            maximum = max(maximum, self.energies.edges[-1])
        if self.energy_range is None:
            self.energy_range = Range1d(minimum, maximum)
        update_reset_range(self.energy_range, minimum, maximum)
        y_range = rate_range(ys, logarithmic)
        if logarithmic and len(minima) > 1:
            y_range.start = max(minima) / 1.2
        notices, renderers, items = [], [], []
        if self.chart is None or self.logarithmic != logarithmic:
            self.logarithmic = logarithmic
            self.layers = {}
            chart = self.chart = figure(
                title=self.title,
                x_range=self.energy_range,
                y_range=y_range,
                x_axis_label="Internal energy (J)",
                y_axis_label="Fragmentation rate (s⁻¹)",
                y_axis_type="log" if logarithmic else "linear",
                height=260,
                sizing_mode="stretch_width",
                tools="pan,wheel_zoom,box_zoom,reset,save",
                name="pathway_rates",
            )
            prepare_toolbar(chart)
            chart.xaxis.ticker = BasicTicker(desired_num_ticks=4)
            chart.xaxis.major_label_policy = NoOverlap()
            chart.xaxis.formatter = BasicTickFormatter(precision=1)
            self.marker = Span(
                dimension="height",
                line_color="#111827",
                line_dash="dashed",
                visible=False,
            )
            chart.add_layout(self.marker)
            self.legend = rate_legend(chart)
            self.histograms = self.add_energy_histograms(chart)
        chart = self.chart
        update_reset_range(chart.y_range, y_range.start, y_range.end)
        for _, label in self.layers.values():
            label.visible = False
        for curve in curves:
            name = self.rates.names[curve.pathway_id]
            color = self.rates.pathway_color(curve.pathway_id)
            if curve.histogram is None:
                notices.append(message(f"Rate curve unavailable: {name}"))
            else:
                if curve.pathway_id not in self.layers:
                    x = self.internal_energies(curve)
                    y = np.asarray(curve.histogram.y, dtype=float).copy()
                    valid = np.isfinite(y) & (y > 0 if logarithmic else y >= 0)
                    y[~valid] = np.nan
                    renderer = chart.line(x, y, color=color, line_width=2)
                    label = readout_label("fragmentation_readout", color)
                    chart.add_layout(label)
                    self.layers[curve.pathway_id] = renderer, label
                renderer, label = self.layers[curve.pathway_id]
                renderers.append(renderer)
                items.append(LegendItem(label=name, renderers=[renderer]))
                self.readouts.append((curve, label))
                if not np.isfinite(renderer.data_source.data["y"]).any():
                    notices.append(
                        message(f"No {'positive ' if logarithmic else ''}rates: {name}")
                    )
        chart.renderers = [*renderers, *self.histograms]
        self.legend.items = items
        self.children = [chart, *notices]
        return self.children

    @staticmethod
    def internal_energies(curve):
        # apitofsim stores k(delta_E); E_internal = delta_E + bonding energy.
        return np.asarray(curve.histogram.x.to("J").magnitude) + float(
            curve.bonding_energy.to("J").magnitude
        )
