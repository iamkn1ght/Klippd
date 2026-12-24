"""Guards for the landing, auth, legal and footer copy and removals."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"


def _web_texts() -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for path in sorted(WEB.rglob("*")):
        if path.is_file() and path.suffix.lower() in {".html", ".js", ".css", ".svg", ".webmanifest"}:
            items.append((str(path.relative_to(WEB)), path.read_text(encoding="utf-8", errors="ignore")))
    return items


def test_no_long_dashes_in_web_text():
    for name, text in _web_texts():
        assert "\u2014" not in text, f"em dash in {name}"
        assert "\u2013" not in text, f"en dash in {name}"
        assert "&mdash;" not in text and "&ndash;" not in text, f"named dash in {name}"
        assert "\\u2014" not in text and "\\u2013" not in text, f"escaped dash in {name}"


def test_no_decorative_arrows_in_web_markup_and_scripts():
    arrows = "\u2190\u2191\u2192\u2193\u2039\u203a\u25b8\u25b9\u279c\u2794"
    for name, text in _web_texts():
        if not name.endswith((".html", ".js")):
            continue
        found = sorted({char for char in arrows if char in text})
        assert not found, f"arrow characters {found} in {name}"
        for entity in ("&rarr;", "&larr;", "&rArr;", "&lArr;", "&larr;", "&rarr;"):
            assert entity not in text, f"{entity} in {name}"


def test_title_is_klippd_on_every_page():
    for path in sorted(WEB.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        assert "<title>Klippd</title>" in text, f"wrong title in {path.name}"
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert '<meta property="og:title" content="Klippd" />' in index
    assert '<meta name="twitter:title" content="Klippd" />' in index
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    assert re.search(r'title:\s*"Klippd"', app_js)


def test_removed_bars_pills_and_limits_section_stay_out():
    removed = (
        "Pending review",
        "Campaign: April launch",
        'data-scroll="limits"',
        'id="limits"',
        "lg-limits",
        ">Limits<",
        '"Limits"',
        "coming soon",
        "not yet",
        "beta limitations",
    )
    for name, text in _web_texts():
        lowered = text.lower()
        for phrase in removed:
            if phrase in ("coming soon", "not yet", "beta limitations"):
                assert phrase not in lowered, f"{phrase!r} in {name}"
            else:
                assert phrase not in text, f"{phrase!r} in {name}"


def test_deleted_auth_sentences_stay_out():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    for sentence in (
        "No fake connections. No invented numbers.",
        "Klippd stores a password hash, never the password.",
        "No workspace name to fill in.",
        "One long video.",
        "Many clips.",
        "No posts without approval.",
        "Upload the source video. Confirm your rights.",
        "Klippd proposes clips with a reason for each.",
        "A reviewer approves or rejects. Approval is recorded.",
        "Publish once, confirm, then read metrics.",
    ):
        assert sentence not in app_js, f"deleted auth sentence is back: {sentence}"


def test_no_email_address_in_web_assets():
    pattern = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    for name, text in _web_texts():
        match = pattern.search(text)
        assert match is None, f"email address {match.group(0) if match else ''} in {name}"


def test_no_section_divider_rules_in_landing_and_auth_css():
    css = (WEB / "styles.css").read_text(encoding="utf-8")
    marker = re.search(r"/\* =+ landing \*/", css)
    assert marker, "landing CSS marker is missing"
    block = css[marker.start() :]
    for decl in ("border-top:", "border-bottom:", "border-block:", "border-block-start:", "border-block-end:"):
        assert decl not in block, f"divider rule {decl} in landing CSS"
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "<hr" not in app_js
    legal = (WEB / "legal" / "legal.css").read_text(encoding="utf-8")
    assert "border-top" not in legal and "border-bottom" not in legal


def test_rehomed_copy_is_present():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '["04", "Approve and export.", "You approve every clip.", "bars"]' in app_js
    assert "Cut long videos into clips. Check every clip against the rules before you export." in app_js
    for line in ("Drop a video.", "Pick your clips.", "Pass the rules.", "Approve and export."):
        assert line in app_js, f"missing how-it-works step: {line}"


def test_no_section_label_chips_on_landing():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    for label in ("How it works", "Rule check", "Review", "Earnings log", "Free during beta", "FAQ"):
        assert f'<span class="lg-chip-outline">{label}</span>' not in app_js, f"section label chip is back: {label}"


def test_logo_is_the_klippd_wordmark_and_low_data_mode_is_gone():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "kGlyph" not in app_js and "k-glyph" not in app_js
    assert '<a class="lg-logo" href="#/" aria-label="Klippd home"><span class="lg-logo-word">Klippd</span></a>' in app_js
    assert '<div class="brand"><div class="brand-name">Klippd</div></div>' in app_js
    for name, text in _web_texts():
        lowered = text.lower()
        assert "low-data" not in lowered and "lowdata" not in lowered, f"low-data copy or code is back in {name}"
    index = (WEB / "index.html").read_text(encoding="utf-8")
    assert "favicon.svg?v=2" in index and "icon-192.png?v=2" in (WEB / "site.webmanifest").read_text(encoding="utf-8")


def test_auth_page_uses_words_not_the_clip_card():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function authView")
    block = app_js[start : app_js.index("/* ----------------------------------------------------------------- shell */", start)]
    assert "auth-visual" not in block and "lg-clip-card" not in block
    assert "<h1>Clip it. Check it. Own it.</h1>" in block


def test_accounts_page_hides_unconfigured_platforms():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    start = app_js.index("async function connectionsView")
    block = app_js[start : app_js.index("/* --------------------------------------------------------------- publishing */", start)]
    assert "not configured" not in block.lower()
    assert "platforms.filter((platform) => platform.configured)" in block
    assert "badge warn" not in block


def test_public_401_does_not_render_loop_on_landing():
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "if (state.token) signOut(false);" in app_js
