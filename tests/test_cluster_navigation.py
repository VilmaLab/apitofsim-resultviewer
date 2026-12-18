import re
import shutil

import pytest
from apitofsim.workflow.db import ExperimentDatabase
from playwright.sync_api import Page, expect

from tests.test_browser import assert_clean_browser, watch_browser_errors
from tests.conftest import serve_database


@pytest.fixture(scope="session", params=[True, False], ids=["shared", "missing"])
def cluster_navigation_server(browser_database, tmp_path_factory, request):
    path = tmp_path_factory.mktemp("cluster-navigation") / "test.apitofsim"
    shutil.copytree(browser_database, path)
    if not request.param:
        db = ExperimentDatabase(path)
        try:
            db.db.execute("insert into pathway values (2, 2, 1, 3)")
            db.db.execute(
                "update single_pathway_experiment_result set pathway_id = 2 where experiment_run_id = 2"
            )
        finally:
            db.close()
    with serve_database(path) as base_url:
        yield base_url


@pytest.mark.parametrize(
    "route", ["cluster", "report", "realizations", "explorer", "spectrogram"]
)
def test_switch_experiment_with_selected_cluster(
    page: Page, cluster_navigation_server, route
):
    live_server = cluster_navigation_server
    errors = watch_browser_errors(page)
    # Navigation does not need live Bokeh plot sessions.
    page.route(
        "**/bokeh/explorer/**",
        lambda route: route.fulfill(body="", content_type="application/javascript"),
    )
    page.set_default_navigation_timeout(60_000)
    path = "/report" if route == "report" else "/experiment/cluster"
    if route not in {"cluster", "report"}:
        path += f"/{route}"
    page.goto(f"{live_server}{path}?experiment=1&cluster=1")
    expect(page.get_by_label("Cluster:")).to_have_value("1")

    page.get_by_label("Experiment:").select_option("2")

    expect(page.get_by_label("Experiment:")).to_have_value("2", timeout=60_000)
    choices = (
        page.get_by_label("Cluster:")
        .locator("option")
        .evaluate_all("options => options.map(option => option.value)")
    )
    if "1" in choices:
        expect(page).to_have_url(re.compile(re.escape(path) + r"\?"))
        expect(page.get_by_label("Cluster:")).to_have_value("1")
    else:
        expect(page).to_have_url(f"{live_server}/experiment/cluster?experiment=2")
        expect(page.get_by_label("Cluster:")).to_have_value("")

    assert_clean_browser(*errors)


def test_constituent_label_navigation(page, browser_database, tmp_path):
    from tests.arrow_fixtures import event, publish_events

    path = tmp_path / "labels.apitofsim"
    shutil.copytree(browser_database, path)
    with ExperimentDatabase(path) as db:
        db.db.execute("""insert into cluster_structure(cluster_id,basis,graph,constituents,provenance)
            values (1,'constituents','','[{"formula":"H2O","common_name":"Water","charge":0,"count":2}]','{}'),
                   (2,'constituents','','[{"formula":"NH4","common_name":"Ammonium","charge":1,"count":1}]','{}')""")
        db.db.execute(
            """update experiment_config set config='{"lengths":[[1,2,3,4,5],"mm"]}' where id=1"""
        )
        db.begin_execution(1, 1, 1, [1], result_id=1, recorded=True)
        publish_events(
            db, [event(1, 0, 0, "init", 0, 0), event(1, 0, 1, "escape", 1, 0.01)]
        )
    with serve_database(path) as url:
        page.goto(url + "/experiment/cluster/spectrogram?experiment=1&cluster=1")
        labels = page.get_by_role("group", name="Cluster labels")
        input_name = labels.get_by_role("link", name="Input name")
        formula = labels.get_by_role("link", name="Constituent formula")
        expect(input_name).to_have_attribute("aria-current", "true")
        before = labels.bounding_box()
        formula.click()
        expect(formula).to_have_attribute("aria-current", "true")
        assert labels.bounding_box() == before
        expect(page.locator("#cluster-select option:checked")).to_contain_text("(H₂O)₂")
        companion = page.locator("#viewer-nav molecule-pill")
        companion.get_by_role("button").hover()
        expect(companion.get_by_role("tooltip")).to_have_text("Water")
        page.get_by_role("link", name="Bokeh", exact=True).click()
        pill = page.locator('#content molecule-pill[common-name="Water"]')
        expect(pill).to_be_visible(timeout=30000)
        expect(pill).to_have_attribute("count", "2")
        spectrum = page.locator("api-spectrogram")
        spectrum.evaluate("""el => {
            window.brushing = [];
            for (const type of ['cluster-hover', 'cluster-leave', 'cluster-select'])
                el.addEventListener(type, e => brushing.push([type, e.detail.clusterId]));
        }""")
        button = pill.get_by_role("button")
        button.hover(timeout=5000)
        tooltip = pill.get_by_role("tooltip")
        expect(tooltip).to_have_text("Water")
        expect(tooltip).to_be_in_viewport(ratio=1)
        bounds = tooltip.bounding_box()
        assert bounds["width"] > bounds["height"]
        expect(spectrum).to_have_js_property("activeCluster", 1)
        page.mouse.move(0, 0)
        expect(tooltip).to_be_hidden()
        expect(spectrum).to_have_js_property("activeCluster", None)
        button.click()
        expect(spectrum).to_have_js_property("selectedCluster", 1)
        assert page.evaluate("brushing") == [
            ["cluster-hover", 1],
            ["cluster-leave", None],
            ["cluster-hover", 1],
            ["cluster-select", 1],
        ]
        page.keyboard.press("Escape")
        expect(tooltip).to_be_hidden()
        page.get_by_role("link", name="Report", exact=True).last.click()
        page.get_by_label("Report:", exact=True).select_option(
            "experiment-cluster-report"
        )
        common_name = page.locator(
            '#report-table .tabulator-cell[tabulator-field="cluster_common_name"]'
        )
        expect(common_name.get_by_text("Parent", exact=True)).to_be_visible()
        expect(page.locator("molecule-pill")).to_have_count(0)
        expect(formula).to_have_attribute("aria-current", "true")
        input_name.click()
        expect(page.locator("#report-table molecule-pill")).to_have_count(0)
        expect(page.locator("#cluster-select option:checked")).to_contain_text("Parent")
        page.get_by_role("link", name="Explorer", exact=True).click()
        legend = (
            page.locator("#explorer-frame")
            .get_by_text("Charged species", exact=True)
            .locator("..")
        )
        for structures in (False, True, False):
            choice = formula if structures else input_name
            if choice.get_attribute("aria-current") != "true":
                choice.click()
            expect(page.get_by_label("Cluster:", exact=True)).to_have_value("1")
            page.get_by_label("Species populations", exact=True).check()
            if structures:
                expect(
                    legend.locator('molecule-pill[common-name="Water"]')
                ).to_be_visible()
                expect(legend).to_contain_text("H₂O")
                pathway = page.locator("#explorer-frame label").filter(
                    has=page.locator('molecule-pill[common-name="Ammonium"]')
                )
                expect(pathway).to_be_visible()
                counts = pathway.evaluate("""label => [...label.querySelectorAll('span')]
                    .map(span => getComputedStyle(span, '::after').content)
                    .filter(content => content.includes('(1)'))""")
                assert len(counts) == 1
            else:
                expect(legend).to_contain_text("Parent")
                expect(legend.locator("molecule-pill")).to_have_count(0)
