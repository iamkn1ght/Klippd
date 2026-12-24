"""R4 clipper UX that needs no external keys."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_generated_sample_video_is_built_in_and_local():
    sample = ROOT / "web" / "sample" / "klippd-sample.mp4"
    assert sample.is_file()
    assert sample.stat().st_size > 10_000
    assert (ROOT / "web" / "sample" / "LICENSES.md").is_file()
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert '/sample/klippd-sample.mp4' in app_js
    assert 'preload="none"' in app_js
    assert "openOnboarding" in app_js


def test_swipe_review_export_copy_low_data_and_clear_stages_are_in_the_app():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "openSwipeReview" in app_js
    assert 'key === "a"' in app_js and 'key === "r"' in app_js and 'key === "e"' in app_js
    assert "Export clip" in app_js and "Copy caption" in app_js
    assert "exportClipAsset" in app_js and "copyText" in app_js
    assert 'id="signout"' in app_js and "low-data" not in app_js.lower()
    assert "STAGE_LABELS" in app_js and "Processing stages" in app_js
    styles = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    assert ".swipe-card" in styles and ".stage-progress" in styles
    tokens = (ROOT / "web" / "tokens.css").read_text(encoding="utf-8")
    assert "--orange: #E85002" in tokens and "--brand: var(--orange)" in tokens
