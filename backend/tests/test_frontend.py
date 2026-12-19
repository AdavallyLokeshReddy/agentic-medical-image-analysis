"""Custom workstation frontend is served same-origin by FastAPI."""

from fastapi.testclient import TestClient

import main


client = TestClient(main.app)


def test_frontend_shell_and_assets_are_served():
    page = client.get("/app/")
    assert page.status_code == 200
    assert "Governed Imaging" in page.text
    assert "RESEARCH PROTOTYPE" in page.text
    assert 'id="analyze"' in page.text
    assert 'id="review-accept"' in page.text
    assert 'id="triage"' in page.text
    assert 'id="triage-level"' in page.text
    assert "GOVERNED TRIAGE PROPOSAL" in page.text
    assert "not a diagnosis" in page.text
    assert 'id="audit"' in page.text
    assert 'id="case-name"' in page.text
    assert 'id="history-search"' in page.text
    assert 'id="history-status"' in page.text
    assert 'id="history-list"' in page.text
    assert "Case history" in page.text
    assert "not a patient name" in page.text
    # Guided 5-step flow: one clear next action, report prominent, drawers secondary.
    for fragment in ['id="next-step"', 'id="progress-bar"', 'data-stage="create"',
                     'data-stage="upload"', 'data-stage="analyze"', 'data-stage="report"',
                     'data-stage="review"', "NEXT STEP", "Human review"]:
        assert fragment in page.text
    assert "01B" not in page.text and "05B" not in page.text

    css = client.get("/app/styles.css")
    js = client.get("/app/app.js")
    assert css.status_code == 200
    assert js.status_code == 200
    assert "purple" not in css.text.lower()
    assert "backdrop-filter" not in css.text.lower()
    # Pristine white theme with restrained emerald accent.
    assert "color-scheme:light" in css.text
    assert "--ivory" in css.text
    assert "--emerald" in css.text
    assert "@keyframes" in css.text
    assert "prefers-reduced-motion" in css.text


def test_frontend_is_connected_to_real_workflow_endpoints():
    js = client.get("/app/app.js").text
    for fragment in [
        'api("/health")',
        'api("/cases",{method:"POST",body:JSON.stringify({name:',
        "/upload",
        "/series",
        "/image-info",
        "/ct-data",
        "/series-info",
        "/preview",
        "/analyze",
        "/analysis",
        "/report",
        "/review/${action}",
        "/audit",
        "503",
        "409",
        "demo stub",
        "renderTriage",
        "triage-approval",
        "approval_state",
        "pending_human_approval",
        "loadHistory",
        "historyQuery",
        "/cases?",
        "history-item",
        "openCase",
        "next-step",
        "progress-bar",
        "countUp",
    ]:
        assert fragment in js


def test_ui_redirect_and_root_advertise_frontend():
    redirect = client.get("/ui", follow_redirects=False)
    assert redirect.status_code in {307, 308}
    assert redirect.headers["location"] == "/app/"
    assert client.get("/").json()["ui"] == "/app/"


def test_stub_notice_is_visible_before_analyze_and_empty_viewer_img_stays_hidden():
    page = client.get("/app/").text
    # The public-demo stub notice is shown before analysis runs: it is not
    # hidden in the served HTML and it precedes the Analyze button.
    assert 'id="stub-warning" class="stub" role="note"' in page
    assert 'id="stub-warning" class="stub" hidden' not in page
    assert "Public demo" in page
    assert "labelled demo stub" in page
    assert "not a model prediction" in page
    assert page.index('id="stub-warning"') < page.index('id="analyze"')

    # Empty DICOM viewer: the preview <img> starts hidden, and the CSS
    # [hidden] rule must win over .viewer img{display:block} so no
    # broken-image icon shows in the placeholder.
    assert '<img id="preview"' in page
    assert 'alt="Middle axial slice preview of the uploaded CT series" hidden>' in page
    css = client.get("/app/styles.css").text
    assert "[hidden]{display:none!important}" in css

    # A fresh / un-analyzed case restores the pre-analyze notice; it is only
    # hidden after a non-stub analysis result renders.
    js = client.get("/app/app.js").text
    assert '$("stub-warning").hidden=false' in js
