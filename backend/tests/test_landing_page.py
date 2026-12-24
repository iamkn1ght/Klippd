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


def test_pricing_cards_show_planned_kes_prices_and_limits():
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    for text in (
        '"Starter"',
        '"Clipper"',
        '"Studio"',
        '"KES 0"',
        '"KES 900"',
        '"KES 2,500"',
        "120 source minutes per month",
        "600 source minutes per month",
        "2,400 source minutes per month",
        "Free during beta. Paid plans start when the beta ends. Beta pricing, may change.",
        "Planned price",
        "Planned limit:",
        "planned, not final",
        "No monthly minute cap is enforced today",
        "There is no checkout on the site",
    ):
        assert text in script, f"Missing pricing text: {text}"
    # Every plan button joins the free beta; there is no checkout.
    start = script.index("const plans = [")
    plans_block = script[start : script.index("app.innerHTML = `", start)]
    assert plans_block.count('cta: "Join the beta"') == 3
    assert "checkout" not in plans_block.lower()
    assert "Tier 1" not in plans_block and "Tier 2" not in plans_block
    assert "Price announced before beta ends" not in script
    # The middle card keeps the highlight.
    assert plans_block.count("hot: true") == 1
    assert 'class="lg-plan${plan.hot ? " hot" : ""} lg-glow lg-reveal"' in script
