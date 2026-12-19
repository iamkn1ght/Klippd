"""The landing page must not show invented view counts or earnings figures."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_landing_page_has_no_invented_view_count_captions():
    web = ROOT / "web"
    texts = []
    for path in sorted(web.rglob("*")):
        if path.suffix.lower() in {".html", ".js", ".css"} and path.is_file():
            texts.append((path.name, path.read_text(encoding="utf-8", errors="ignore")))
    joined = "\n".join(text for _, text in texts)
    for caption in ("1.2M", "480K", "2.4M", "1,200,000", "480,000", "2,400,000"):
        assert caption not in joined, f"Found invented count {caption} in web/"
    assert "views" in joined
