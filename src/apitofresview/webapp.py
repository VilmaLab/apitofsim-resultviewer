"""The result viewer's Starlette application."""

from collections import Counter
import importlib.util
import json
from contextlib import asynccontextmanager
from functools import partial
from importlib.resources import files
from io import StringIO
from math import ceil
from os import environ
from typing import Annotated, Literal, get_args
from urllib.parse import urlencode

import duckdb
from apitofsim.plotting.report import get_report
from apitofsim.workflow.db import ExperimentDatabase
from apitofsim.workflow.structures import cluster_annotations
from bokeh.server.asgi import BokehASGI
from workingtitle.bokeh.embed import bokeh_document
from mplbed import (
    mplbed_starlette,
    safe_html,
)
from pydantic import BaseModel, BeforeValidator, Field, model_validator
from starlette.applications import Starlette
from starlette.responses import RedirectResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates
from workingtitle.pydanticstarlette import (
    LenientInt,
    OptionalPositiveInt,
    PositiveInt,
    Sorters,
    lenient_int,
    query_params,
)

from .cluster_labels import structure_labels
from .modes import mode_label, simulation_mode
from .recordings import NO_RECORDED_EVENTS

# This is a guard against a Panel bug with BokehASGI if we accidentally end up with Panel installed.
# Can probably be removed at some point.
if importlib.util.find_spec("panel") is not None:
    import panel.io.resources as panel_resources

    panel_resources.RESOURCE_MODE = "cdn"


def _resource_dir(rel):
    return str(files("apitofresview") / rel)


OVERVIEW_REPORT_TYPES = [
    "cluster-report",
    "pathway-report",
    "experiment-pathway-report",
    "experiment-cluster-report",
    "experiment-summary",
    "spectrogram",
]

EXPERIMENT_REPORT_TYPES = [
    "experiment-pathway-report",
    "experiment-cluster-report",
    "spectrogram",
]

EXPERIMENT_VIEWS = [
    ("overview", "experiment", "Overview"),
    ("report", "report", "Report"),
    ("survivals", "survivals", "Survivals"),
    ("cluster", "cluster", "Cluster"),
]

CLUSTER_VIEWS = [
    ("report", "report", "Report"),
    ("spectrogram", "spectrogram", "Spectrogram"),
    ("realizations", "realizations", "Realizations"),
    ("explorer", "explorer", "Explorer"),
]

DEFAULT_REPORT_PAGE_SIZE = 40
# The page sizes the report table accepts: the UI's fixed size and the one
# the tests paginate with.
PAGE_SIZES = (40, 100)

ReportType = Literal[
    "cluster-report",
    "pathway-report",
    "experiment-pathway-report",
    "experiment-cluster-report",
    "experiment-summary",
    "spectrogram",
]
assert set(get_args(ReportType)) == set(OVERVIEW_REPORT_TYPES) | set(
    EXPERIMENT_REPORT_TYPES
), "keep ReportType in sync"

# Query values arrive as strings; coerce to int before the Literal check.
PageSize = Annotated[Literal[40, 100], BeforeValidator(int)]
assert set(get_args(get_args(PageSize)[0])) == set(PAGE_SIZES), "keep PageSize in sync"


class ReportParamsBase(BaseModel):
    """Parameters shared by the report data and report download endpoints."""

    report: ReportType
    experiment: OptionalPositiveInt = None

    @model_validator(mode="after")
    def experiment_filtering(self):
        if self.experiment is not None and self.report not in EXPERIMENT_REPORT_TYPES:
            raise ValueError("Report cannot be filtered by experiment")
        return self


class ReportDataParams(ReportParamsBase):
    """Strict parameters for the paginated report JSON endpoint."""

    page: PositiveInt = 1
    size: PageSize = DEFAULT_REPORT_PAGE_SIZE
    cluster: OptionalPositiveInt = None
    sorters: Sorters = Field(default_factory=list, validation_alias="sort")


class ExperimentParams(BaseModel):
    """Lenient parameters for pages keyed on an experiment run."""

    experiment: LenientInt = None


class ClusterPageParams(BaseModel):
    """Lenient parameters for cluster sub-pages.

    Kept as raw strings because they are forwarded to Bokeh/Mplbed verbatim;
    numeric use goes through lenient_int.
    """

    experiment: int
    cluster: int


class SpectrogramParams(ClusterPageParams):
    labels: bool = True


class RealizationsParams(ClusterPageParams):
    panel: Literal["all", "cumulative", "bars"] = "all"
    rescale: Literal["equal", "schematic", "none"] = "schematic"


class ReportPageParams(BaseModel):
    """Lenient parameters for the report page itself (navigation state)."""

    report: str = ""
    experiment: LenientInt = None


def get_experiment_choices(db):
    experiment_choices = []
    df = db.experiment_overview_query().fetchdf()
    for row in df.itertuples():
        pathway_desc = mode_label(
            db, row.experiment_run_id, row.is_single_pathway
        ).lower()
        label = (
            f"#{row.experiment_run_id} {row.config_name} run at {row.start_time} "
            f"({pathway_desc}, success rate: {row.successes}/{row.successes + row.failures})"
        )
        value = row.experiment_run_id
        experiment_choices.append((label, value))
    return experiment_choices


def get_experiment_overview(db, experiment):
    """Return display-ready run metadata and configuration for one experiment."""
    row = (
        db.experiment_overview_query(experiment)
        .select(
            "experiment_run_id, config_name, start_time, successes, failures, "
            "is_single_pathway, config, run_config"
        )
        .fetchone()
    )
    if row is None:
        return None

    start_time = row[2]
    return {
        "experiment_run_id": row[0],
        "config_name": row[1],
        "start_time": f"{start_time.day} {start_time:%b %Y, %H:%M:%S}",
        "successes": row[3],
        "failures": row[4],
        "pathway_mode": mode_label(db, experiment, row[5]),
        "configuration": {
            "experiment_config": json.loads(row[6]),
            "run_config": json.loads(row[7]),
        },
    }


def get_cluster_choices(db, experiment, *, labels=None):
    """The clusters occurring in the given experiment run, as (label, value)."""
    if experiment is None:
        return []
    df = (
        db.experiment_clusters_query(experiment)
        .select("cluster_id, cluster_common_name, cluster_atomic_mass")
        .distinct()
        .order("cluster_atomic_mass, cluster_common_name")
        .fetchdf()
    )
    annotations = cluster_annotations(db.db, df.cluster_id.tolist())
    labels = labels or {}
    duplicates = Counter(
        labels[i].text if i in labels else name
        for i, name in zip(df.cluster_id, df.cluster_common_name, strict=True)
    )
    choices = []
    for row in df.itertuples():
        annotation = annotations[row.cluster_id]
        label = row.cluster_common_name
        if entry := labels.get(row.cluster_id):
            label = entry.text
            if duplicates[label] > 1:
                label += f" ({row.cluster_common_name})"
        if variant := annotation["variant"].get("label"):
            label += f" · {variant}"
        choices.append((f"{label} ({row.cluster_atomic_mass} amu)", row.cluster_id))
    return choices


def url_with(request, name, **params):
    """Build a URL for a named route, dropping empty query parameters."""
    url = str(request.url_for(name))
    if uses_structures(request):
        params.setdefault("cluster_labels", "constituents")
    query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return f"{url}?{query}" if query else url


def report_types_for(experiment):
    return EXPERIMENT_REPORT_TYPES if experiment is not None else OVERVIEW_REPORT_TYPES


def selected_report(report, experiment):
    return report if report in report_types_for(experiment) else ""


def quote_identifier(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def paginated_report(
    db,
    report_type,
    page,
    sorters,
    experiment=None,
    cluster=None,
    size=DEFAULT_REPORT_PAGE_SIZE,
    labels=None,
):
    """Return the total row count and one sorted page of a report."""
    offset = (page - 1) * size
    if report_type == "spectrogram":
        if labels:
            import pandas as pd
            from apitofsim.plotting.spectrogram import get_intensities

            runs = db.experiment_overview_query(experiment).fetchdf()
            frames = [
                get_intensities(
                    db,
                    experiment_id=run.experiment_run_id,
                    cluster_id=cluster,
                    is_single_pathway=run.is_single_pathway,
                    include_product_id=True,
                )
                for run in runs.itertuples()
            ]
            if not frames:
                return 0, pd.DataFrame()
            df = pd.concat(frames)
            for role in ("parent", "product"):
                df[f"{role}_name"] = [
                    labels[i].text if i in labels else name
                    for i, name in zip(
                        df[f"{role}_id"], df[f"{role}_name"], strict=True
                    )
                ]
        else:
            df = get_report(db, report_type)
        if experiment is not None:
            df = df[df["experiment_run_id"] == experiment]
        if cluster is not None:
            df = df[df["parent_id"] == cluster]
        columns = set(df.columns)
        for field, _ in sorters:
            if field not in columns:
                raise ValueError("Unknown sort field")
        if sorters:
            df = df.sort_values(
                by=[field for field, _ in sorters],
                ascending=[direction == "asc" for _, direction in sorters],
            )
        return len(df), df.iloc[offset : offset + size]

    relation = db.db.table(report_type.replace("-", "_"))
    if experiment is not None:
        relation = relation.filter(
            duckdb.ColumnExpression("experiment_run_id")
            == duckdb.ConstantExpression(experiment)
        )
    if cluster is not None:
        relation = relation.filter(
            duckdb.ColumnExpression("cluster_id") == duckdb.ConstantExpression(cluster)
        )
    columns = set(relation.columns)
    for field, _ in sorters:
        if field not in columns:
            raise ValueError("Unknown sort field")
    if labels:
        # Sort the whole relation by the displayed text before paginating.
        replacements = []
        for field in relation.columns:
            if field.endswith("_common_name"):
                structure = field.removesuffix("_common_name") + "_structure_name"
                if structure in columns:
                    replacements.append(f"coalesce({structure}, {field}) as {field}")
        if replacements:
            relation = relation.select("* replace (" + ", ".join(replacements) + ")")
    if sorters:
        order = ", ".join(
            f"{quote_identifier(field)} {direction.upper()}"
            for field, direction in sorters
        )
        relation = relation.order(order)
    row_count = relation.count("*").fetchone()[0]
    return row_count, relation.limit(size, offset=offset).fetchdf()


def selected_cluster(request, clusters):
    cluster = lenient_int(request.query_params.get("cluster"))
    return cluster if cluster in {value for _, value in clusters} else None


def uses_structures(request):
    return request.query_params.get("cluster_labels") == "constituents" and bool(
        request.app.state.structure_labels
    )


def head_context(request):
    return {
        "mpl_head": safe_html.head_content(core=True),
    }


def nav_context(request):
    """Values the navigation chrome in base.html needs on every page."""
    db = request.app.state.db
    experiment = lenient_int(request.query_params.get("experiment"))
    report = selected_report(request.query_params.get("report", ""), experiment)
    labels = request.app.state.structure_labels if uses_structures(request) else {}
    clusters = get_cluster_choices(db, experiment, labels=labels)
    cluster = selected_cluster(request, clusters)
    # Parameters the experiment picker carries over, minus anything we dropped.
    query_params = dict(request.query_params)
    query_params.pop("report", None)
    query_params.pop("cluster", None)
    if cluster is not None:
        query_params["cluster"] = cluster
    if report:
        query_params["report"] = report
    return {
        "labels_available": bool(request.app.state.structure_labels),
        "using_structures": bool(labels),
        "selected_label": labels.get(cluster),
        "switch_url": (
            request.url.remove_query_params("cluster_labels")
            if labels
            else request.url.include_query_params(cluster_labels="constituents")
        ),
        "experiments": get_experiment_choices(db),
        "experiment": experiment,
        "clusters": clusters,
        "cluster": cluster,
        "experiment_views": EXPERIMENT_VIEWS,
        "cluster_views": CLUSTER_VIEWS,
        "report": report,
        "report_types": report_types_for(experiment),
        "query_params": query_params,
        "url_with": url_with,
    }


templates = Jinja2Templates(
    directory=_resource_dir("templates"),
    context_processors=[head_context, nav_context],
)


async def overview(request):
    return templates.TemplateResponse(
        request,
        "overview.html",
        {
            "section": "overview",
            "route": "overview",
        },
    )


@query_params(ExperimentParams)
async def experiment(request, params):
    experiment_id = params.experiment
    return templates.TemplateResponse(
        request,
        "experiment.html",
        {
            "section": "experiment",
            "view": "overview",
            "route": "experiment",
            "overview": (
                get_experiment_overview(request.app.state.db, experiment_id)
                if experiment_id is not None
                else None
            ),
        },
    )


async def select_experiment(request):
    params = dict(request.query_params)
    route = params.pop("next", "experiment")
    routes = {name for _, name, _ in EXPERIMENT_VIEWS + CLUSTER_VIEWS}
    if route not in routes:
        route = "experiment"
    experiment = lenient_int(params.get("experiment"))
    clusters = get_cluster_choices(request.app.state.db, experiment)
    cluster = selected_cluster(request, clusters)
    if (params.get("cluster") and cluster is None) or (
        route in {"spectrogram", "realizations", "explorer"} and cluster is None
    ):
        return RedirectResponse(url_with(request, "cluster", experiment=experiment))
    return RedirectResponse(url_with(request, route, **params))


async def comparison(request):
    return templates.TemplateResponse(
        request,
        "comparison.html",
        {
            "section": "comparison",
            "route": "comparison",
        },
    )


@query_params(ReportPageParams)
async def report(request, params):
    experiment = params.experiment
    report_type = selected_report(params.report, experiment)
    return templates.TemplateResponse(
        request,
        "report.html",
        {
            "report_data_url": url_with(
                request,
                "report_data",
                report=report_type,
                experiment=experiment,
                cluster=lenient_int(request.query_params.get("cluster")),
            ),
            "report_download_url": url_with(
                request,
                "report_download",
                report=report_type,
                experiment=experiment,
            ),
            "section": "experiment" if experiment is not None else "overview",
            "view": "report",
            "route": "report",
        },
    )


@query_params(ReportDataParams)
async def report_data(request, params):
    db = request.app.state.db
    labels = request.app.state.structure_labels if uses_structures(request) else {}
    row_count, df = paginated_report(
        db,
        params.report,
        params.page,
        params.sorters,
        experiment=params.experiment,
        cluster=params.cluster,
        size=params.size,
        labels=labels,
    )

    last_page = max(1, ceil(row_count / params.size))
    data = df.to_json(orient="records")
    content = f'{{"last_page":{last_page},"last_row":{row_count},"data":{data}}}'
    if labels:
        fields = {}
        used = set()
        for field in df.columns:
            if field.endswith("_common_name") or field in (
                "parent_name",
                "product_name",
            ):
                id_field = field.removesuffix("_name").removesuffix("_common") + "_id"
                if id_field in df:
                    fields[field] = id_field
                    used.update(df[id_field].dropna())
        metadata = json.dumps(
            {
                "fields": fields,
                "html": {int(i): labels[i].html for i in used if i in labels},
            }
        )
        content = content[:-1] + ',"cluster_labels":' + metadata + "}"
    return Response(content, media_type="application/json")


@query_params(ReportParamsBase)
async def report_download(request, params):
    db = request.app.state.db
    csv = StringIO()
    df = get_report(db, params.report)
    if params.experiment is not None:
        df = df[df["experiment_run_id"] == params.experiment]
    df.to_csv(csv, index=False)
    return Response(
        csv.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{params.report}.csv"',
        },
    )


@query_params(ExperimentParams)
async def survivals(request, params):
    from apitofsim.plotting.survivals import plot_survival
    from mplbed import safe_html

    db = request.app.state.db
    fig = plot_survival(db, params.experiment, structure_names=uses_structures(request))
    return templates.TemplateResponse(
        request,
        "survivals.html",
        {
            "section": "experiment",
            "view": "survivals",
            "route": "survivals",
            "survivals": safe_html.figure_html(fig),
        },
    )


async def cluster(request):
    return templates.TemplateResponse(
        request,
        "cluster.html",
        {
            "section": "experiment",
            "view": "cluster",
            "route": "cluster",
        },
    )


def spectrogram_mpl(db, experiment, cluster, *, labels=True, structure_names=False):
    from apitofsim.plotting.spectrogram import get_intensities

    from .plotting.spectrogram import matplotlib_spectrogram

    df = get_intensities(
        db,
        experiment_id=experiment,
        cluster_id=cluster,
        structure_names=structure_names,
        is_single_pathway=get_is_single_pathway(db, experiment, cluster),  # type: ignore[arg-type]
    )
    return safe_html.figure_html(
        matplotlib_spectrogram(df, labels=labels), on_close="remove"
    )


@query_params(SpectrogramParams)
async def spectrogram_page(request, params):
    db = request.app.state.db
    script = bokeh_document(
        request,
        "/spectrogram",
        arguments={
            "experiment": params.experiment,
            "cluster": params.cluster,
            "labels": str(params.labels).lower(),
            "cluster_labels": request.query_params.get("cluster_labels", "input"),
        },
    )
    spectrogram = spectrogram_mpl(
        db,
        params.experiment,
        params.cluster,
        labels=params.labels,
        structure_names=uses_structures(request),
    )

    return templates.TemplateResponse(
        request,
        "spectrogram.html",
        {
            "section": "experiment",
            "view": "spectrogram",
            "route": "spectrogram",
            "spectrogram_bokeh": script,
            "spectrogram_mpl": spectrogram,
            "labels": params.labels,
        },
    )


@query_params(RealizationsParams)
async def realizations(request, params):
    from apitofsim.plotting.events import (
        PANELS,
        NoRecordedEventsError,
        plot_events_cluster,
    )

    db = request.app.state.db
    experiment_id = params.experiment
    cluster_id = params.cluster
    is_single_pathway = get_is_single_pathway(db, experiment_id, cluster_id)
    notice = None
    fig_html = ""
    mode = simulation_mode(db, experiment_id)
    if mode in ("CLUSTER_TREE", "PATHWAY_AT_A_TIME") or is_single_pathway:
        if (
            db.events_query(run_id=experiment_id, parent=cluster_id).limit(1).fetchone()
            is None
        ):
            notice = NO_RECORDED_EVENTS
        elif mode == "CLUSTER_TREE":
            notice = "Realization outcome plots do not yet support cluster-tree histories. Use the Explorer to inspect their recorded events."
        else:
            notice = "Realization outcome plots do not support pathway-at-a-time runs. Use the Explorer to inspect their recorded events."
    else:
        panels = PANELS if params.panel == "all" else ("schematic", params.panel)
        try:
            fig = plot_events_cluster(
                db,
                experiment_id,
                is_single_pathway,
                cluster_id,
                rescale=params.rescale,
                panels=panels,
            )
        except NoRecordedEventsError:
            notice = NO_RECORDED_EVENTS
        else:
            fig_html = safe_html.figure_html(fig)
    return templates.TemplateResponse(
        request,
        "realizations.html",
        {
            "section": "experiment",
            "view": "realizations",
            "route": "realizations",
            "panel": params.panel,
            "rescale": params.rescale,
            "fig": fig_html,
            "notice": notice,
            "panel_opts": [
                ("all", "Cumulative outcomes and regional bars"),
                ("cumulative", "Cumulative outcomes"),
                ("bars", "Regional bars"),
            ],
            "rescale_opts": ["none", "equal", "schematic"],
        },
    )


@query_params(ClusterPageParams)
async def explorer(request, params):
    script = bokeh_document(
        request,
        "/explorer",
        resources=None,
        arguments={
            "cluster_labels": request.query_params.get("cluster_labels", "input"),
            "experiment": params.experiment,
            "cluster": params.cluster,
        },
    )
    return templates.TemplateResponse(
        request,
        "explorer.html",
        {
            "section": "experiment",
            "view": "explorer",
            "route": "explorer",
            "explorer_bokeh": script,
        },
    )


def get_is_single_pathway(db, experiment, cluster):
    if experiment is None or cluster is None:
        return None
    row = (
        db.experiment_clusters_query(experiment, cluster)
        .select("is_single_pathway")
        .fetchone()
    )
    return row[0] if row else None


def spectrogram_bokeh(db, doc, *, structure_names=None):
    import holoviews
    from apitofsim.plotting.spectrogram import basic_spectrogram, get_intensities
    from apitofsim.transmission import transform_intensity
    from bokeh.layouts import layout
    from workingtitle.bokeh.workspace import prepare_toolbar

    args = doc.session_context.request.arguments

    def arg(name):
        vals = args.get(name)
        return lenient_int(vals[-1].decode()) if vals else None

    experiment = arg("experiment")
    cluster = arg("cluster")
    if structure_names is None:
        structure_names = args.get("cluster_labels") == [b"constituents"]
    df = get_intensities(
        db,
        experiment_id=experiment,
        cluster_id=cluster,
        structure_names=structure_names,
        include_product_id=structure_names,
        is_single_pathway=get_is_single_pathway(db, experiment, cluster),  # type: ignore[arg-type]
    )
    transmission_model = args.get("transmission_model")
    if transmission_model is not None:
        transmission_model = transmission_model[-1].decode()
    transform_intensity(df, transmission_model)
    renderer = holoviews.renderer("bokeh").instance(mode="server")
    labels = args.get("labels", [b"true"])[-1].decode().lower() == "true"
    plot = renderer.get_plot(basic_spectrogram(df, scale="sum"), doc)
    figure = plot.state
    figure.width *= 2
    y_max = 1.15 if labels else 1
    figure.y_range.end = y_max
    figure.y_range.reset_end = y_max
    figure.x_range.bounds = (0, 2 * figure.x_range.end)
    figure.y_range.bounds = (0, y_max)
    prepare_toolbar(figure)
    if labels:
        from .plotting.spectrogram import bokeh_labels

        parts = (
            structure_labels(db.db, df.product_id.unique().tolist())
            if structure_names
            else {}
        )
        bokeh_labels(figure, df, parts)
    root = layout(  # type: ignore[call-arg]
        [[figure]], sizing_mode="fixed"
    )
    doc.add_root(root)


def explorer_bokeh(db, doc, *, layout="viewport", structure_names=None):
    """Build the Explorer with viewport, contained, or intrinsic page sizing.

    Contained layout fills a definitely sized parent; page layout grows with its
    content. Fullscreen temporarily uses viewport sizing in every mode.
    """
    from apitofresview.plotting.explorer import build_document

    args = doc.session_context.request.arguments

    def arg(name):
        vals = args.get(name)
        return lenient_int(vals[-1].decode()) if vals else None

    experiment = arg("experiment")
    cluster = arg("cluster")
    build_document(
        db,
        doc,
        experiment,
        cluster,
        layout=layout,
        structure_names=(
            args.get("cluster_labels") == [b"constituents"]
            if structure_names is None
            else structure_names
        ),
    )


def create_app(
    database_path=None, debug=True, *, database_paths=None, histogram_store=None
):
    """Serve an experiment database directory or a caller-supplied connection.

    The directory defaults to the ``DATABASE`` environment variable. When using
    an attached connection, pass its result directory's ``DatabasePaths`` and
    the ``HistogramStore`` for the catalog that owns the histogram tables.
    """
    if database_path is None:
        database_path = environ["DATABASE"]

    db = ExperimentDatabase(
        database_path,
        readonly=True,
        database_paths=database_paths,
        histogram_store=histogram_store,
    )
    try:
        db.histogram_store.premap()
    except BaseException:
        db.close()
        raise
    search_path = db.db.execute("select current_setting('search_path')").fetchone()[0]
    session_databases = set()

    def build_bokeh_document(build, doc):
        # Bokeh initializes and updates different documents concurrently. A
        # cursor shares the app's snapshot but has its own query state.
        connection = db.db.cursor()
        try:
            connection.execute("set search_path = ?", [search_path])
            session_db = ExperimentDatabase(
                (connection, None),
                readonly=True,
                database_paths=db.database_paths,
                histogram_store=db.histogram_store,
            )
        except BaseException:
            connection.close()
            raise

        def close_session(_session_context):
            session_databases.discard(session_db)
            session_db.close()

        try:
            build(session_db, doc)
            doc.on_session_destroyed(close_session)
        except BaseException:
            session_db.close()
            raise
        session_databases.add(session_db)

    bokeh = BokehASGI(
        {
            "/spectrogram": partial(build_bokeh_document, spectrogram_bokeh),
            "/explorer": partial(build_bokeh_document, explorer_bokeh),
        }
    )

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            try:
                await bokeh.core.stop()
                # A document whose initialization was cancelled during shutdown
                # may never have been published as a session.
                for session_db in session_databases:
                    session_db.close()
                session_databases.clear()
            finally:
                db.close()

    app = Starlette(
        debug=debug,
        lifespan=lifespan,
        routes=[
            Route("/", overview, name="overview"),
            Route("/experiment", experiment, name="experiment"),
            Route("/experiment/select", select_experiment, name="select_experiment"),
            Route("/report", report, name="report"),
            Route("/report/data", report_data, name="report_data"),
            Route("/report/download", report_download, name="report_download"),
            Route("/experiment/survivals", survivals, name="survivals"),
            Route("/experiment/cluster", cluster, name="cluster"),
            Route(
                "/experiment/cluster/spectrogram", spectrogram_page, name="spectrogram"
            ),
            Route(
                "/experiment/cluster/realizations", realizations, name="realizations"
            ),
            Route("/experiment/cluster/explorer", explorer, name="explorer"),
            Route("/comparison", comparison, name="comparison"),
            Mount(
                "/static", StaticFiles(directory=_resource_dir("static")), name="static"
            ),
            Mount("/bokeh", bokeh, name="bokeh"),
        ],
    )
    app.state.structure_labels = structure_labels(db.db)
    app.state.db = db
    mplbed_starlette.setup(app)
    return app
