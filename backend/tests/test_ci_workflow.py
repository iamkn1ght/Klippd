"""CI failure output and the mobile signed-in header."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_ci_prints_failing_test_summary_on_failure():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert workflow.count("if: failure()") == 2
    assert workflow.count("Show failing test summary (SQLite)") == 1
    assert workflow.count("Show failing test summary (PostgreSQL)") == 1
    assert workflow.count("short test summary info") == 2
    assert workflow.count("tail -n 50 pytest-sqlite.log") == 1
    assert workflow.count("tail -n 50 pytest-postgres.log") == 1
    # The summary step must run before the artifact upload in both jobs.
    assert workflow.index("Show failing test summary (SQLite)") < workflow.index("Upload test log (SQLite)")
    assert workflow.index("Show failing test summary (PostgreSQL)") < workflow.index("Upload test log (PostgreSQL)")


def test_mobile_header_shows_own_email_with_ellipsis_and_title():
    css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    assert "max-width: 120px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis" not in css
    mobile = css[css.index("@media (max-width: 900px)") :]
    assert ".sidebar-foot .who { font-size: 11px; line-height: 1.35; min-width: 0;" in mobile
    assert (
        ".sidebar-foot .who .who-email { display: block; overflow: hidden; text-overflow: ellipsis; "
        "white-space: nowrap; max-width: min(54vw, 240px); }"
    ) in mobile
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert 'class="who-email" title="${esc(state.me?.email || "")}">${esc(state.me?.email || "")}</span>' in app_js
