// Match apitofsim.relayout_labels: rotate -45 degrees, visit peaks from
// right to left, then move each box up in five-pixel diagonal steps until
// it clears the placed labels and the spectrum. Recompute in screen space.
// A replacement peak set supplies plain text, never arbitrary HTML.
if (cb_obj.name === "spectrogram_peaks") {
  const { mass, intensity, text, cluster_id } = cb_obj.data;
  const visible = mass.map((_, i) => i).filter((i) => intensity[i] > 0);
  for (const pill of source._pills ?? []) pill?.remove();
  source._pills = null;
  source.data = {
    cluster_id: visible.map((i) => cluster_id[i]),
    mass: visible.map((i) => mass[i]),
    intensity: visible.map((i) => intensity[i]),
    text: visible.map((i) => text?.[i] ?? String(cluster_id[i])),
    html: visible.map(() => ""),
    x: visible.map(() => NaN),
    y: visible.map(() => NaN),
  };
}
cancelAnimationFrame(source._labelFrame);
source._labelFrame = requestAnimationFrame(async () => {
  const width = plot.inner_width,
    height = plot.inner_height;
  if (!(width > 0 && height > 0)) return;
  const xmin = plot.x_range.start,
    ymin = plot.y_range.start;
  const data = source.data;
  const view = Bokeh.index.find_one(plot);
  // Canvas exports retain the Unicode text glyph. On screen, cover that glyph
  // with the corresponding measured group of interactive pills.
  if (!source._pills && data.html.some(Boolean) && view) {
    source._pills = data.html.map((html, i) => {
      if (!html) return null;
      const node = document.createElement("span");
      node.innerHTML = html; // structure_labels escapes every database value
      node.style.cssText =
        "position:absolute;visibility:hidden;z-index:1;cursor:pointer;white-space:nowrap;transform-origin:bottom left;transform:translateY(-100%) rotate(-45deg);background:white;font:10pt sans-serif";
      for (const pill of node.querySelectorAll("molecule-pill"))
        pill.setAttribute("floating", "");
      const hover = (active) =>
        node.dispatchEvent(
          new CustomEvent("peak-hover", {
            bubbles: true,
            composed: true,
            detail: active ? data.cluster_id[i] : null,
          }),
        );
      node.onpointerenter = node.onfocusin = () => hover(true);
      node.onpointerleave = node.onfocusout = () => hover(false);
      node.onclick = () =>
        node.dispatchEvent(
          new CustomEvent("peak-select", {
            bubbles: true,
            composed: true,
            detail: data.cluster_id[i],
          }),
        );
      view.canvas_view.overlays_el.appendChild(node);
      return node;
    });
    await customElements.whenDefined("molecule-pill");
    if (source.data !== data) return;
    await Promise.all(
      source._pills.flatMap((node) =>
        node
          ? Array.from(
              node.querySelectorAll("molecule-pill"),
              (p) => p.updateComplete,
            )
          : [],
      ),
    );
  }
  if (source.data !== data) return;
  for (const node of source._pills ?? [])
    if (node) node.style.visibility = "hidden";
  const context = document.createElement("canvas").getContext("2d");
  context.font = "10pt sans-serif";
  const c = Math.SQRT1_2;
  const rotate = (x, y) => [(x + y) * c, (y - x) * c];
  const unrotate = (x, y) => [(x - y) * c, (x + y) * c];
  const order = data.mass
    .map((_, i) => i)
    .sort((a, b) => data.mass[b] - data.mass[a] || a - b);
  const metrics = data.text.map((text) => context.measureText(text));
  source._pills?.forEach((node, i) => {
    if (node) node.style.minWidth = Math.ceil(metrics[i].width + 2) + "px";
  });
  const sizes = metrics.map((m, i) => {
    const node = source._pills?.[i];
    return [
      Math.max(m.width, node?.offsetWidth ?? 0) + 4,
      Math.max(
        m.actualBoundingBoxAscent + m.actualBoundingBoxDescent,
        node?.offsetHeight ?? 0,
      ) + 4,
    ];
  });
  // Segment/rectangle intersection in the rotated coordinate system.
  function intersects(box, line) {
    let lo = 0,
      hi = 1;
    for (let axis = 0; axis < 2; axis++) {
      const start = line[0][axis],
        delta = line[1][axis] - start;
      if (Math.abs(delta) < 1e-10) {
        if (start < box[axis] || start > box[axis + 2]) return false;
      } else {
        const a = (box[axis] - start) / delta;
        const b = (box[axis + 2] - start) / delta;
        lo = Math.max(lo, Math.min(a, b));
        hi = Math.min(hi, Math.max(a, b));
        if (lo > hi) return false;
      }
    }
    return true;
  }
  // Fit in screen space before committing any range or label changes.
  // Text keeps its pixel size as the peaks move, so recompute collisions
  // after each reduction of the area occupied by the data.
  const xmax = Math.max(initialRight, ...data.mass);
  const ymax = plot.y_range.end;
  function layout(dataWidth) {
    const sx = (x) => ((x - xmin) * dataWidth) / (xmax - xmin);
    const sy = (y) => ((y - ymin) * height) / (ymax - ymin);
    const spikes = data.mass.map((mass, i) => [
      rotate(sx(mass), 0),
      rotate(sx(mass), sy(data.intensity[i])),
    ]);
    const boxes = [],
      positions = [];
    let top = 0,
      right = 0;
    for (const i of order) {
      const px = sx(data.mass[i]),
        py = sy(data.intensity[i]);
      const [rx, ry] = rotate(px, py);
      const [w, h] = sizes[i];
      let offset = Math.max(5, h + 4 - px / c),
        box;
      while (true) {
        box = [
          rx + offset - 2,
          ry + offset - 2,
          rx + offset + w,
          ry + offset + h,
        ];
        const overlaps = boxes.some(
          (b) =>
            box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1],
        );
        if (!overlaps && !spikes.some((line) => intersects(box, line))) break;
        offset += 5;
      }
      boxes.push(box);
      const [lx, ly] = unrotate(rx + offset, ry + offset);
      positions[i] = [lx, ly];
      right = Math.max(right, lx + w * c + 6);
      top = Math.max(top, ly + (w + h) * c + 6);
    }
    return { positions, top, right };
  }

  // Adjust only the mass range. Leave at least 220px for the peaks,
  // growing the plot if a long label still cannot fit.
  let dataWidth = width;
  let result = layout(dataWidth);
  while (result.right > width && dataWidth > 220) {
    dataWidth = Math.max(220, dataWidth - Math.ceil(result.right - width));
    result = layout(dataWidth);
  }
  if (result.right > width) {
    plot.width += Math.ceil(result.right - width);
    return;
  }
  // Reserve label space outside the intensity scale, keeping the height
  // of the data frame and the position of its axis title unchanged.
  const previous = plot.min_border_top ?? plot.min_border;
  const margin = Math.max(plot.min_border, Math.ceil(result.top - height));
  if (margin !== previous) {
    plot.height += margin - previous;
    plot.min_border_top = margin;
  }
  const dx = (x) => xmin + (x * (xmax - xmin)) / dataWidth;
  const dy = (y) => ymin + (y * (ymax - ymin)) / height;
  plot.x_range.end = dx(width);
  const xs = [],
    ys = [],
    x = [],
    y = [];
  for (const [i, [lx, ly]] of result.positions.entries()) {
    const node = source._pills?.[i];
    if (node) {
      node.style.left = view.frame.bbox.left + lx + "px";
      node.style.top = margin + height - ly + "px";
      node.style.visibility = "visible";
    }
    x.push(dx(lx));
    y.push(dy(ly));
    xs.push([data.mass[i], data.mass[i], dx(lx + 5)]);
    ys.push([data.intensity[i], y[i], dy(ly + 5)]);
  }
  source.data = { ...data, x, y };
  leaders.data = { xs, ys };
});
