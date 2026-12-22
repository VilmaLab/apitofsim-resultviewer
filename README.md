# apitofsim-resultviewer

Read-only web viewer for APi-ToF simulation results.

🤖 LLM generated.

Cluster labels use their input names by default. When the database contains constituent structures, choose **Constituent formula** under **Cluster labels** in the top bar to show formulas in selectors and plots. Report tables always show the original view columns and values. Clusters without a constituent structure keep their input names. The page URL records the selected mode. Changing it in the Explorer reloads the same experiment and cluster and resets the plot controls.

## Installing

Download the build for your platform from the
[latest release](../../releases/latest), unpack it, and run `apitofresview`
(`APiToF Result Viewer.app` on macOS).

The builds are not code-signed, so:

- **macOS**: Gatekeeper will refuse to open a downloaded app. Clear the
  quarantine flag once, after moving it to `/Applications`:

  ```bash
  xattr -dr com.apple.quarantine "/Applications/APiToF Result Viewer.app"
  ```

- **Windows**: SmartScreen shows "Windows protected your PC". Choose
  _More info_ → _Run anyway_.

On Windows and macOS the viewer opens in its own window. On Linux it starts a
local server and opens your usual browser, because the native window there
would need a system WebKitGTK installation.

## Running

Pass the APi-ToF experiment database directory to the viewer.

```sh
apitofresview --database /path/to/experiments.apitofsim
```

or set the database directory in the environment.

```sh
export DATABASE=/path/to/experiments.apitofsim
apitofresview
```

Copy or move the whole database directory after closing it. When present,
the event archive and `histograms_N.mmap` files travel with the experiment.
Summary and spectrogram views
also work for runs without recordings.

### Options

| Option            | Effect                                                |
| ----------------- | ----------------------------------------------------- |
| `--database PATH` | Experiment database directory (overrides `$DATABASE`) |
| `--port N`        | Serve on a fixed port instead of a free one           |
| `--no-window`     | Serve only; don't open a window or a browser          |
| `--no-browser`    | Don't open a browser                                  |
| `--debug`         | Show tracebacks in the browser                        |

<details>
<summary>Embedding the Explorer</summary>

Pass an `apitofsim.workflow.db.ExperimentDatabase` opened with `readonly=True`.
When wrapping an attached DuckDB connection, pass the result directory's
`DatabasePaths` as `database_paths`.

`explorer_bokeh(db, doc, layout=...)` (`apitofresview.webapp`) and
`build_document(db, doc, experiment, cluster, layout=...)`
(`apitofresview.plotting.explorer`) support:

- `"viewport"` (default): fills the remaining viewport below the Explorer.
- `"contained"`: fills an explicitly sized parent.
- `"page"`: grows with content, including in content-sized iframes.

Viewport and contained layouts scroll controls, plots, and details independently.
Fullscreen fills the screen; exiting restores the chosen layout and sidebars.

### Parent-sized region

Use `layout="contained"` with a Bokeh server template such as:

```html
{% extends base %} {% block contents %}
<section id="explorer-host">
  {% for root in roots %} {{ embed(root) }} {% endfor %}
</section>
<style>
  #explorer-host {
    height: clamp(320px, 60dvh, 720px);
    min-height: 0;
    min-width: 0;
    box-sizing: border-box;
  }
  #explorer-host > div {
    height: 100%;
    min-height: 0;
    min-width: 0;
  }
</style>
{% endblock %}
```

The containing block needs a definite height; intervening wrappers need resolvable
heights too. Constrained grid/flex regions work with `min-height: 0; min-width: 0`.
Use `box-sizing: border-box` for padded/bordered hosts and avoid root margins.
The Explorer fills the host's content box and follows parent resizes.

### Bounded iframe

Use `layout="viewport"` inside a host-sized iframe:

```html
<iframe
  src="https://viewer.example/explorer?experiment=1&cluster=1"
  title="Simulation Explorer"
  allow="fullscreen"
  allowfullscreen
  style="display: block; width: 100%; height: clamp(320px, 65dvh, 760px); border: 0; box-sizing: border-box;"
></iframe>
```

Disable content-driven iframe autosizing for this view to prevent resize feedback.
Fullscreen requires permission from the host and any enclosing frames.

Stable region classes are `.explorer-bokeh-frame`, `.explorer-controls`,
`.explorer-center`, `.explorer-plots`, and `.explorer-details`; some are inside
Bokeh shadow roots.

</details>

## Cluster-tree exploration

The Explorer uses apitofsim 0.27's persisted execution trees. Expand branches to
select outcome leaves independently; parent checkboxes select their whole
subtree. Folding preserves selection, and facets show complete histories.
Routes reaching the same species remain separate. Facets show charged daughters;
hover to see the full pathway. Escape repeats the current daughter. Unobserved
branches are hidden by default; enable **Show empty pathways** beneath the
tree to reveal them. These branches do not consume pathway colors.

Escape colors follow the final charged daughter, starting at green. When recorded
routes share a daughter, **Distinguish identical escapees by pathway** enables
separate route colors while retaining existing daughter colors where possible.
**Group escapes**, available in cluster-tree mode, groups their realization markers
by default. Individual
fragmentation and escape event checkboxes also filter cumulative and bar counts
without changing the selected-realization denominator.

Regional bars count every recorded fragmentation per selected realization, so
they can exceed one. The cumulative plot counts first-level fragmentations and
escapes by default. Click the cumulative icon beside a branch to count that
node's immediate outcomes instead; the denominator remains all selected
histories in the facet. Fragmentation details show → charged daughter, with the
full pathway on hover. Before/after rows share time and position, while energy
and motion remain independently inspectable. Gas collision rates follow the
selected state's species. Interrupted histories remain incomplete.

**Fragmentation rate** pools energy samples and shows all simulated pathways
across the tree by default. Enable **Facet by history** to see each route's
energy distribution and outgoing curves together. The blue histogram follows
the selected realization through the tree. The energy marker and rate readouts
appear in the facet for the inspected event. Use the pathway count button to
select curves independently of the main tree. A pathway shared by multiple
routes has one selection across those routes.

Enable **Species populations** under **Views** to see charged ions per selected
realization. Each facet uses its own selected cohort as the denominator. A
continuing split tracks the persisted simulated daughter. A terminal split adds
each charged product, so the total can exceed one ion per realization. The
same species keeps its band across the initial zone, chambers, and escape.
Escaped ions and terminal products carry forward through the end of the plot.
Missing or interrupted histories contribute only where a species can be
resolved. The species legend uses stable colors across facets and display
options, borrowing pathway colors where possible.

Population plots follow the selected X coordinate. Time uses recorded event
times. For axial distance and schematic coordinates, a state change uses the
furthest recorded axial position reached so far, so backtracking cannot
reverse the order of changes. The population view uses complete selected
histories and is independent of event checkboxes and cumulative subtree scope.

<details>
<summary>Development, building, and tests</summary>

## Embedding the standalone spectrogram

The Bokeh spectrogram runs in the browser without a Bokeh server session.
Load the matching BokehJS runtime before the packaged
`static/components/api-spectrogram.js` bundle. Also load
`static/components/molecule-pill.js` when using constituent labels.

Prepare a pandas frame with `product_id`, `atomic_mass` and `intensity` columns.
Use stable integer cluster IDs. Labels use `product_label`, then `product_name`,
then the ID. The viewer uses `scale="sum"` for relative intensity. For a planning
preview, use unit intensities and a fixed mass range.

Choose `labels="always"` (default, also `True`) for permanent labels,
`"never"` (also `False`) for no labels, or `"hover"` to show a floating label
on hover, linked highlighting or touch. The latter two modes stretch to the
available width. Pass `marker_toggle=True` on linked plots to add a toolbar
button for hiding and restoring peak markers. Markers start enabled.
For hover labels, pass a `structures` mapping of cluster IDs
to ClusterLabel objects for all potential variants. These pills survive peak
replacement and fall back to plain text for unknown IDs.

```python
from apitofresview.plotting.spectrogram import build_spectrogram, spectrogram_json

figure = build_spectrogram(frame, labels='hover', max_mass=500)
spectrum = spectrogram_json(figure)
```

Include the serialized figure in a Jinja template. The helper escapes HTML and
preserves the order of Bokeh model definitions.

```html
<api-spectrogram linked style="display: block">
  <script type="application/json">
    {{ spectrum }}
  </script>
</api-spectrogram>
```

- Add `linked` to opt into peak interaction and selection. Omit it for a
  display-only spectrum. Hover labels still work when requested.
- Set `activeCluster` for hover and `selectedCluster` for persistent selection.
  Both accept a numeric ID or `null`. The corresponding attributes are
  `active-cluster` and `selected-cluster`.
- Listen for `cluster-hover`, `cluster-leave` and `cluster-select` on the element.
  Each event carries `detail.clusterId` and `detail.clusterIds`. Leaving clears
  the hover ID. Repeated taps cycle through coincident peaks. In hover mode,
  `detail.touch` identifies taps so hosts can keep the label visible.
- Hover or focus a constituent pill to read its common name and highlight its
  peak. Activating the label selects that cluster, even for coincident peaks.
- Assign `peaks` an array of `{clusterId, mass, intensity, text?}` objects to
  replace the data in place. Supply display intensities in the existing axis
  range and plain text for replacement labels. Selection persists.
- Listen for `spectrogram-ready` after embedding. Permanently labelled plots adjust the
  mass range and reserve extra space above the 0–1 intensity axis as needed.
  The toolbar provides fullscreen and save.

## Developing

```bash
uv sync --group build
npm install && npm run build     # build the frontend into the package
uv run apitofresview --database /path/to/experiments.apitofsim
```

`DATABASE=/path/to/experiments.apitofsim uv run uvicorn apitofresview.webapp:create_app --factory` also works if you
want a plain ASGI server. Build the frontend assets first; this entry point
does not check or build them.

### Using a development copy of apitofsim

Check out apitofsim as a sibling directory of apitofsim-resultviewer. From the
apitofsim-resultviewer directory, run:

```bash
./install_dev.sh
```

This creates `.venv-local` from the release lockfile, installs Meson build
tools, and installs the sibling apitofsim checkout as an editable package
explicitly into `.venv-local/bin/python`. Building apitofsim also requires a
C++ toolchain and its native dependencies, including TBB >=2023.0 and
Eigen >=3.4.

Set `UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT=.venv-local` when running development
commands. Disabling sync preserves the editable install instead of restoring
the pinned release wheel.

```bash
UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT=.venv-local uv run apitofresview \
  --database /path/to/experiments.apitofsim
```

To check the selected interpreter and simulator installation without importing
or rebuilding apitofsim:

```bash
UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT=.venv-local uv run python -c \
  'import sys, importlib.metadata as m; print(sys.executable); print(m.distribution("apitofsim").read_text("direct_url.json"))'
```

The output should show `.venv-local/bin/python`, the sibling apitofsim
checkout, and `"editable": true`. To switch back to the pinned release, drop
`UV_NO_SYNC` and `UV_PROJECT_ENVIRONMENT` (or remove `.venv-local`).

### Frontend assets

Client-side dependencies (Alpine, htmx, Tabulator, Tailwind) are pulled from
npm and bundled into `src/apitofresview/static/index.js` /
`src/apitofresview/static/index.css`. These generated files are Git-ignored and
must be built in a fresh checkout:

```sh
npm install
npm run build       # one-off build
npm run watch       # rebuild on change (css + js)
```

The desktop command checks these assets at startup and rebuilds them when
sources change. `--reload` also watches the frontend sources and templates.
PyInstaller forces a fresh build before bundling; the frozen app validates its
bundled assets without running npm. Browser tests start through the CLI, which
builds the assets before serving. A direct ASGI launch does not build them.

Sources live in `src/js/index.ts` (bundle entry) and `src/css/index.css`
(Tailwind v4 entry, scanning `src/apitofresview/templates/` for utility
classes). This mirrors the setup in apitofsim-web.

### Building a release locally

Build the native Explorer extension with a C/C++ compiler and Miniforge.
The build uses the oneTBB-enabled Numba fork from [frankier/numba#1](https://github.com/frankier/numba/pull/1).

```bash
tbb_version=2023.1.0
if [ "$(uname -s)" = Linux ]; then tbb_version=2022.0.0; fi
CONDA_PINNED_PACKAGES="tbb-devel=$tbb_version" conda env create -f scripts/explorer-kernels.yml
conda activate explorer-kernels
python -m pip install --no-build-isolation --no-deps \
  "numba @ git+https://github.com/frankier/numba.git@53da7d0f1940e959cf1896b7cc2be8f31b7ac048"
python scripts/build_explorer_kernels.py
conda deactivate

uv sync --locked --no-dev --group build --no-install-package numba --no-install-package llvmlite
uv run --no-sync pyinstaller apitofresview.spec --noconfirm --clean
./dist/apitofresview/apitofresview --smoke-test
```

The desktop bundle ships the compiled Explorer extension and the oneTBB
runtime. Source installs continue to compile these kernels through Numba JIT.

`--smoke-test` creates a temporary database, checks HTTP routes and static
assets, and exercises the plotting and Explorer kernels. In frozen builds
it also verifies that Numba and llvmlite cannot be imported. To run it from
source, use `uv run apitofresview --smoke-test`.

CI builds Linux x86-64, Windows x86-64, and macOS arm64 on every push and
attaches the bundles to a GitHub Release on tags matching `v*`. On Linux,
extract the `.tar.xz` with `tar -xf apitofresview-linux-x86_64.tar.xz`.

## Tests

Install Chromium once, then run pytest. The suite starts the viewer through its
CLI against a temporary DuckDB database and drives it through a real browser.

```sh
uv run playwright install chromium
uv run pytest
```

</details>
