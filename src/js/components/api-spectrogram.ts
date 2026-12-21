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
  canvas_view: { events_el: HTMLElement };
  frame: { x_scale: Scale; y_scale: Scale };
  model: {
    document: {
      get_model_by_name(name: string): { data: Columns };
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

  render() {
    return html`<div
      @peak-hover=${this.labelHover}
      @peak-select=${this.labelSelect}
    ></div>`;
  }

  private labelHover(event: CustomEvent<number | null>) {
    event.stopPropagation();
    cancelAnimationFrame(this.frame);
    this.hover(event.detail == null ? [] : [event.detail]);
  }

  private labelSelect(event: CustomEvent<number>) {
    event.stopPropagation();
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
    const { model, canvas_view } = views.roots[0];
    const existing = model.js_event_callbacks;
    const callbacks = new Map(
      existing instanceof Map ? existing : Object.entries(existing),
    );
    callbacks.set("mousemove", [
      (point: Point) => {
        cancelAnimationFrame(this.frame);
        this.frame = requestAnimationFrame(() => {
          const ids = this.hit(point);
          canvas_view.events_el.style.cursor = ids.length ? "pointer" : "";
          this.hover(ids);
        });
      },
    ]);
    callbacks.set("mouseleave", [
      () => {
        cancelAnimationFrame(this.frame);
        canvas_view.events_el.style.cursor = "";
        this.hover([]);
      },
    ]);
    const select = (point: Point) => {
      const ids = this.hit(point);
      this.select(ids);
    };
    // Bokeh emits doubletap instead of tap for the second rapid click.
    callbacks.set("tap", [select]);
    callbacks.set("doubletap", [select]);
    model.js_event_callbacks = callbacks;
    this.refresh();
    this.dispatchEvent(new Event("spectrogram-ready"));
  }

  private source(name: string) {
    return this.views!.roots[0].model.document.get_model_by_name(
      "spectrogram_" + name,
    );
  }

  private hit({ sx, sy }: Point) {
    const { x_scale, y_scale } = this.views!.roots[0].frame;
    const { mass, intensity, cluster_id } = this.source("peaks").data;
    let distance = 9;
    const ids: number[] = [];
    for (let i = 0; i < mass.length; i++) {
      if (!(intensity[i] > 0)) continue;
      const dx = Math.abs(x_scale.compute(mass[i]) - sx);
      if (
        dx > distance ||
        sy < y_scale.compute(intensity[i]) - 8 ||
        sy > y_scale.compute(0) + 8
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
        detail: { clusterId, clusterIds },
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
  }
}
customElements.define("api-spectrogram", ApiSpectrogram);
