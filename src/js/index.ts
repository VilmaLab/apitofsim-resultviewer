import AlpineModule from "alpinejs";
import persist from "@alpinejs/persist";
import HtmxModule from "htmx.org";
import "htmx-ext-sse";
import "@alenaksu/json-viewer";
import { TabulatorFull as Tabulator } from "tabulator-tables";

declare global {
  var Alpine: typeof AlpineModule;
  var htmx: typeof HtmxModule;
  var Tabulator: typeof import("tabulator-tables").TabulatorFull;
}

window.htmx = HtmxModule;
window.Tabulator = Tabulator;

AlpineModule.plugin(persist);
window.Alpine = AlpineModule;
AlpineModule.start();

// Report rows are loaded a page at a time; the server applies sorting before
// returning each page so column sorting always covers the complete report.
window.addEventListener("DOMContentLoaded", () => {
  const el = document.querySelector<HTMLElement>("#report-table");
  if (el && el.dataset.url) {
    new Tabulator(el, {
      ajaxURL: el.dataset.url,
      autoColumns: true,
      columnDefaults: {
        maxWidth: 320,
        tooltip: true,
      },
      pagination: true,
      paginationMode: "remote",
      paginationSize: 40,
      paginationCounter: "rows",
      sortMode: "remote",
    });
  }
});

// The Explorer retains its Bokeh document when HTMX replaces the navigation.
document.addEventListener("htmx:afterSwap", () => {
  const toggle = document.querySelector("#viewer-nav [role=switch]");
  if (!toggle) return;
  const bokeh = (
    window as Window & {
      Bokeh?: {
        documents: Array<{
          get_model_by_name(name: string): { active: boolean } | null;
        }>;
      };
    }
  ).Bokeh;
  for (const doc of bokeh?.documents ?? []) {
    const mode = doc.get_model_by_name("cluster_label_mode");
    if (mode) mode.active = toggle.getAttribute("aria-checked") === "true";
  }
});
