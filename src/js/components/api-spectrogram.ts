import { LitElement, html } from "lit";

// BokehJS is provided by the host, matching the Python serializer.
type Peak = {
  clusterId: number;
  mass: number;
  intensity: number;
  text?: string;
};
type Point = { sx: number; sy: number };
type Scale = { compute(value: number): number };
type Columns = {
  mass: number[];
  intensity: number[];
  cluster_id?: number[];
  text?: string[];
};
interface PlotView {
  canvas_view: { events_el: HTMLElement; overlays_el: HTMLElement };
  frame: { x_scale: Scale; y_scale: Scale; bbox: { right: number } };
  model: {
    toolbar: {
      tools: { name: string; active: boolean; callback?: () => void }[];
    };
    renderers: {
      data_source?: { name: string; data: Columns };
      glyph: { line_color: { value: string } };
    }[];
    document: {
      get_model_by_name(name: string): { data: Columns; tags: unknown[] };
    };
    js_event_callbacks: Map<string, unknown[]> | Record<string, unknown[]>;
  };
}
interface Views {
  roots: PlotView[];
  clear(): void;
}
declare const Bokeh: {
  embed: { embed_item(item: unknown, target: HTMLElement): Promise<Views> };
  documents: PlotView["model"]["document"][];
};

function dispose(views: Views) {
  const doc = views.roots[0].model.document;
  views.clear();
  const index = Bokeh.documents.indexOf(doc);
  if (index >= 0) Bokeh.documents.splice(index, 1);
}

class ApiSpectrogram extends LitElement {
  static properties = {
    activeCluster: { attribute: "active-cluster", type: Number },
    selectedCluster: { attribute: "selected-cluster", type: Number },
    peaks: { attribute: false },
  };
  declare activeCluster: number | null;
  declare selectedCluster: number | null;
  declare peaks: Peak[] | undefined;
  private views?: Views;
  private frame = 0;
  private generation = 0;
  private tooltip?: HTMLDivElement;
  private labels = new Map<number, string>();
  private markersVisible = true;
  private markers = new Map<string, HTMLDivElement>();
  private resize = new ResizeObserver(() => {
    this.positionLabel();
    this.drawMarkers();
  });
  private touch = false;

  render() {
    return html`<div
      @peak-hover=${this.labelHover}
      @peak-select=${this.labelSelect}
    ></div>`;
  }

  private labelHover(event: CustomEvent<number | null>) {
    event.stopPropagation();
    if (!this.hasAttribute("linked")) return;
    cancelAnimationFrame(this.frame);
    this.hover(event.detail == null ? [] : [event.detail]);
  }

  private labelSelect(event: CustomEvent<number>) {
    event.stopPropagation();
    if (!this.hasAttribute("linked")) return;
    this.select([event.detail]);
  }

  connectedCallback() {
    super.connectedCallback();
    void this.mount(++this.generation);
  }

  disconnectedCallback() {
    super.disconnectedCallback();
    ++this.generation;
    cancelAnimationFrame(this.frame);
    this.resize.disconnect();
    this.markers.clear();
    this.tooltip?.remove();
    this.tooltip = undefined;
    document.removeEventListener("pointerdown", this.clearTouch, true);
    if (this.views) dispose(this.views);
    this.views = undefined;
  }

  private async mount(generation: number) {
    await this.updateComplete;
    if (generation !== this.generation) return;
    const item = JSON.parse(
      this.querySelector('script[type="application/json"]')!.textContent!,
    );
    const views = await Bokeh.embed.embed_item(
      item,
      this.renderRoot.querySelector("div")!,
    );
    if (generation !== this.generation) {
      dispose(views);
      return;
    }
    this.views = views;
    const { canvas_view } = views.roots[0];
    const [mode, labels] = this.source("peaks").tags;
    if (mode === "hover") {
      this.labels = new Map(labels as [number, string][]);
      const tip = document.createElement("div");
      tip.setAttribute("role", "tooltip");
      tip.hidden = true;
      tip.style.cssText =
        "position:absolute;pointer-events:none;z-index:2;max-width:calc(100% - 8px);width:max-content;box-sizing:border-box;overflow-wrap:anywhere;padding:4px;background:white;border:1px solid #d1d5db;border-radius:6px;color:black;font:10pt sans-serif";
      canvas_view.overlays_el.append(tip);
      this.tooltip = tip;

      this.resize.observe(tip);
      canvas_view.events_el.addEventListener("pointerdown", (e) => {
        this.touch = e.pointerType === "touch";
      });
    }
    if (this.tooltip || this.hasAttribute("linked")) {
      this.resize.observe(canvas_view.overlays_el);
      this.bindPeaks(views.roots[0]);
    }
    this.refresh();
    this.drawMarkers();
    this.dispatchEvent(new Event("spectrogram-ready"));
  }

  private bindPeaks({ model, canvas_view }: PlotView) {
    const toggle = model.toolbar.tools.find(
      (tool) => tool.name === "spectrogram_markers",
    );
    this.markersVisible = toggle?.active ?? true;
    if (toggle) {
      // Bokeh flips the active state after executing the action.
      toggle.callback = () => {
        this.markersVisible = !toggle.active;
        this.drawMarkers();
      };
    }
    const existing = model.js_event_callbacks;
    const callbacks = new Map(
      existing instanceof Map ? existing : Object.entries(existing),
    );
    callbacks.set("mousemove", [
      (point: Point) => {
        cancelAnimationFrame(this.frame);
        this.frame = requestAnimationFrame(() => {
          const ids = this.hit(point);
          canvas_view.events_el.style.cursor =
            ids.length && this.hasAttribute("linked") ? "pointer" : "";
          this.hover(ids);
        });
      },
    ]);
    callbacks.set("mouseleave", [
      () => {
        cancelAnimationFrame(this.frame);
        canvas_view.events_el.style.cursor = "";
        if (!this.touch) this.hover([]);
      },
    ]);
    const select = (point: Point) => {
      const ids = this.hit(point);
      if (this.hasAttribute("linked")) this.select(ids);
      if (this.touch && ids.length) {
        this.hover([
          this.hasAttribute("linked") ? this.selectedCluster! : ids[0],
        ]);
        document.addEventListener("pointerdown", this.clearTouch, {
          capture: true,
          once: true,
        });
      }
    };
    // Bokeh emits doubletap instead of tap for the second rapid click.
    callbacks.set("tap", [select]);
    callbacks.set("doubletap", [select]);
    model.js_event_callbacks = callbacks;
  }

  private clearTouch = () => {
    this.touch = false;
    this.hover([]);
  };

  private positionLabel() {
    const tip = this.tooltip;
    if (!tip || tip.hidden || !this.views) return;
    const { frame, canvas_view } = this.views.roots[0];
    const { mass, intensity } = this.source("active").data;
    const box = canvas_view.overlays_el.getBoundingClientRect();
    const x = frame.x_scale.compute(mass[0]);
    const y = frame.y_scale.compute(intensity[0]);
    const width = tip.offsetWidth,
      height = tip.offsetHeight;
    const left = Math.max(0, -box.left),
      top = Math.max(0, -box.top);
    const right = Math.min(frame.bbox.right, innerWidth - box.left);
    const bottom = Math.min(box.height, innerHeight - box.top);
    // Keep the toolbar clear and prefer a side placement for unit-height peaks.
    const above = y - height - 8 >= top;
    const preferredX = above
      ? x - width / 2
      : x + width + 12 <= right
        ? x + 8
        : x - width - 8;
    tip.style.left =
      Math.max(left + 4, Math.min(preferredX, right - width - 4)) + "px";
    tip.style.top =
      Math.max(
        top + 4,
        Math.min(above ? y - height - 8 : y + 8, bottom - height - 4),
      ) + "px";
  }

  private showLabel(index: number) {
    const tip = this.tooltip;
    if (!tip) return;
    const { cluster_id, intensity, text } = this.source("peaks").data;
    tip.hidden = index < 0 || !(intensity[index] > 0);
    if (tip.hidden) return;
    const id = cluster_id![index];
    const pills = this.labels.get(id);
    if (pills) {
      // Only escaped ClusterLabel markup from the Python figure is trusted.
      tip.innerHTML = pills;
      const group = tip.querySelector("span");
      if (group) group.style.flexWrap = "wrap";
    } else {
      tip.textContent = text?.[index] ?? String(id);
    }
    this.positionLabel();
  }

  private source(name: string) {
    return this.views!.roots[0].model.document.get_model_by_name(
      "spectrogram_" + name,
    );
  }

  private drawMarkers() {
    if (!this.views || !this.hasAttribute("linked")) return;
    if (!this.markersVisible) {
      for (const marker of this.markers.values()) marker.remove();
      this.markers.clear();
      return;
    }
    const { frame, canvas_view, model } = this.views.roots[0];
    const base = frame.y_scale.compute(0);
    const stale = new Set(this.markers.keys());
    // Follow Bokeh paint order so hover takes precedence over selection.
    for (const { data_source, glyph } of model.renderers) {
      if (!data_source) continue;
      const normal = data_source.name === "spectrogram_peaks";
      if (
        !normal &&
        data_source.name !== "spectrogram_selected" &&
        data_source.name !== "spectrogram_active"
      )
        continue;
      const { mass, intensity } = data_source.data;
      for (let i = 0; i < mass.length; i++) {
        const y = frame.y_scale.compute(intensity[i]);
        const height = base - y;
        if (!(height > 0) || (normal && height >= 10)) continue;
        const key = mass[i] + ":" + intensity[i];
        stale.delete(key);
        let marker = this.markers.get(key);
        if (!marker) {
          marker = document.createElement("div");
          marker.className = "peak-marker";
          marker.style.cssText =
            "position:absolute;pointer-events:none;width:5px;height:5px;box-sizing:border-box;border:1px solid currentColor;border-radius:50%;transform:translate(-50%,-50%)";
          this.markers.set(key, marker);
          canvas_view.overlays_el.append(marker);
        }
        marker.style.left = frame.x_scale.compute(mass[i]) + "px";
        marker.style.top = y + "px";
        marker.style.color = glyph.line_color.value;
        marker.style.backgroundColor = normal ? "white" : "currentColor";
      }
    }
    for (const key of stale) {
      this.markers.get(key)!.remove();
      this.markers.delete(key);
    }
  }

  private hit({ sx, sy }: Point) {
    const { x_scale, y_scale } = this.views!.roots[0].frame;
    const { mass, intensity, cluster_id } = this.source("peaks").data;
    const base = y_scale.compute(0);
    let distance = 9;
    const ids: number[] = [];
    for (let i = 0; i < mass.length; i++) {
      if (!(intensity[i] > 0)) continue;
      const dx = Math.abs(x_scale.compute(mass[i]) - sx);
      if (
        dx > distance ||
        sy < Math.min(y_scale.compute(intensity[i]) - 8, base - 10) ||
        sy > base + 8
      )
        continue;
      if (dx < distance) ids.length = 0;
      distance = dx;
      ids.push(cluster_id![i]);
    }
    return ids;
  }

  private select(ids: number[]) {
    if (!ids.length) return;
    // Repeated taps cycle through indistinguishable peaks.
    const current =
      this.selectedCluster == null ? -1 : ids.indexOf(this.selectedCluster);
    this.selectedCluster = ids[(current + 1) % ids.length];
    this.notify("cluster-select", this.selectedCluster, ids);
  }

  private hover(ids: number[]) {
    const id = ids[0] ?? null;
    if (id === (this.activeCluster ?? null)) return;
    this.activeCluster = id;
    this.notify(id === null ? "cluster-leave" : "cluster-hover", id, ids);
  }

  private notify(type: string, clusterId: number | null, clusterIds: number[]) {
    this.dispatchEvent(
      new CustomEvent(type, {
        bubbles: true,
        composed: true,
        detail: { clusterId, clusterIds, touch: this.touch },
      }),
    );
  }

  protected updated(changed: Map<string, unknown>) {
    if (!this.views) return;
    if (changed.has("peaks")) this.refresh();
    else {
      if (changed.has("activeCluster"))
        this.highlight("active", this.activeCluster);
      if (changed.has("selectedCluster"))
        this.highlight("selected", this.selectedCluster);
    }
    this.drawMarkers();
  }

  private refresh() {
    if (this.peaks) {
      this.source("peaks").data = {
        cluster_id: this.peaks.map((p) => p.clusterId),
        mass: this.peaks.map((p) => p.mass),
        intensity: this.peaks.map((p) => p.intensity),
        text: this.peaks.map((p) => p.text ?? String(p.clusterId)),
      };
    }
    this.highlight("active", this.activeCluster);
    this.highlight("selected", this.selectedCluster);
  }

  private highlight(name: string, id: number | null) {
    const { mass, intensity, cluster_id } = this.source("peaks").data;
    const i = id == null ? -1 : cluster_id!.indexOf(id);
    this.source(name).data =
      i < 0
        ? { mass: [], intensity: [] }
        : { mass: [mass[i]], intensity: [intensity[i]] };
    if (name === "active") this.showLabel(i);
  }
}
customElements.define("api-spectrogram", ApiSpectrogram);
