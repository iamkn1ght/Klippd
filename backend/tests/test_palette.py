"""Palette and contrast checks for the web app.

Colour values live only in web/tokens.css. Every other CSS file and every
inline style must use the tokens. Text pairs meet WCAG AA contrast.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"

PALETTE = {
    "#e85002",  # branding orange
    "#000000",  # black
    "#f9f9f9",  # white
    "#a7a7a7",  # light gray
    "#646464",  # gray
    "#333333",  # dark gray
    "#d9c3ab",  # gradient start
    "#f16001",  # gradient second stop
    "#c10801",  # gradient third stop
}
COLOUR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|(?<![\w-])(?:rgba?|hsla?)\(")
NAMED_COLOUR = re.compile(
    r"(?<![\w-])(white|black|red|green|blue|yellow|orange|gray|grey|silver|purple|pink|brown|navy|teal|cyan|magenta)(?![\w-])",
    re.I,
)
STYLE_BLOCK = re.compile(r"<style[^>]*>(.*?)</style>", re.S | re.I)
STYLE_ATTR = re.compile(r'style="([^"]*)"', re.I)
COMMENT = re.compile(r"/\*.*?\*/", re.S)


def _strip_css_comments(text: str) -> str:
    return COMMENT.sub("", text)


def _css_files() -> list[Path]:
    return sorted(p for p in WEB.rglob("*.css") if p.name != "tokens.css")


def _inline_css() -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for path in sorted(WEB.rglob("*.html")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in STYLE_BLOCK.finditer(text):
            items.append((f"{path.relative_to(WEB)}:style", m.group(1)))
        for m in STYLE_ATTR.finditer(text):
            items.append((f"{path.relative_to(WEB)}:style-attr", m.group(1)))
    for path in sorted(WEB.rglob("*.js")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in STYLE_ATTR.finditer(text):
            items.append((f"{path.relative_to(WEB)}:style-attr", m.group(1)))
    return items


def _sources() -> list[tuple[str, str]]:
    items = []
    for path in _css_files():
        items.append((str(path.relative_to(WEB)), _strip_css_comments(path.read_text(encoding="utf-8"))))
    items.extend((name, _strip_css_comments(css)) for name, css in _inline_css())
    return items


def test_tokens_file_defines_exactly_the_palette():
    text = _strip_css_comments((WEB / "tokens.css").read_text(encoding="utf-8"))
    found = {h.lower() for h in re.findall(r"#[0-9a-fA-F]{3,8}\b", text)}
    assert found == PALETTE, f"tokens.css hex set differs: {sorted(found ^ PALETTE)}"
    assert "#ffffff" not in text.lower() and "#fff" not in text.lower()
    assert not re.search(r"(?<![\w-])(?:rgba?|hsla?)\(", text)
    grad = re.search(r"--brand-grad:\s*linear-gradient\(([^;]+)\);", text)
    assert grad, "brand gradient token is missing"
    stops = [s.strip() for s in grad.group(1).split(",") if not s.strip().endswith("deg")]
    assert stops == ["var(--brand-sand)", "var(--brand-hot)", "var(--brand-deep)", "var(--brand-end)"]
    order = [text.index(f"{name}: #{value}") for name, value in (
        ("--brand-sand", "D9C3AB"), ("--brand-hot", "F16001"), ("--brand-deep", "C10801"), ("--brand-end", "000000")
    )]
    assert order == sorted(order), "palette gradient order is wrong"


def test_no_colour_outside_palette_in_css_or_inline_styles():
    problems: list[str] = []
    for name, css in _sources():
        for m in COLOUR_LITERAL.finditer(css):
            token = m.group(0).lower()
            if token.startswith("#") and token in PALETTE:
                continue
            problems.append(f"{name}: {token}")
        for m in NAMED_COLOUR.finditer(css):
            problems.append(f"{name}: named colour {m.group(1)}")
    assert not problems, "Colours outside the palette:\n" + "\n".join(problems[:20])


def test_no_pure_white_in_web_sources():
    for path in sorted(WEB.rglob("*")):
        if path.suffix.lower() in {".css", ".html", ".js"}:
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            assert "#ffffff" not in text and "#fff;" not in text and "#fff)" not in text, path


def _luminance(hex_colour: str) -> float:
    value = hex_colour.lstrip("#")
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_main_text_and_button_contrast_pairs():
    assert contrast("#f9f9f9", "#000000") >= 7.0   # body text, AAA
    assert contrast("#a7a7a7", "#000000") >= 4.5   # muted body text
    assert contrast("#000000", "#e85002") >= 4.5   # black text on orange button
    assert contrast("#e85002", "#000000") >= 4.5   # pending status word
    assert contrast("#f9f9f9", "#333333") >= 4.5   # text on dark card
    # These two are below AA on black, so they must not be small text colours.
    assert contrast("#646464", "#000000") < 4.5
    assert contrast("#c10801", "#000000") < 4.5


def test_gray_and_deep_red_are_not_text_colours():
    for path in _css_files():
        text = _strip_css_comments(path.read_text(encoding="utf-8"))
        for rule in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
            selector, body = rule.group(1).strip(), rule.group(2)
            before = "::before" in selector or ":before" in selector
            for decl in re.finditer(r"(?<![\w-])color:\s*([^;]+);", body):
                value = decl.group(1).lower()
                if before and "var(--brand-deep)" in value and "content" in body:
                    continue  # the cross icon, not text
                for bad in ("var(--gray)", "var(--brand-deep)", "var(--err)"):
                    assert bad not in value, f"{path.name}: {selector} uses {bad} as text colour"


def test_svg_assets_use_palette_only():
    paths = sorted(WEB.rglob("*.svg"))
    assert paths, "no SVG assets found"
    for path in paths:
        hexes = {h.lower() for h in re.findall(r"#[0-9a-fA-F]{3,8}\b", path.read_text(encoding="utf-8"))}
        assert hexes <= PALETTE, f"{path.name} has colours outside the palette: {sorted(hexes - PALETTE)}"


def test_inline_svg_uses_palette_only():
    inline: list[tuple[str, str]] = []
    for path in sorted(list(WEB.rglob("*.js")) + list(WEB.rglob("*.html"))):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for block in re.findall(r"<svg\b.*?</svg>", text, re.S):
            for hex_colour in re.findall(r"#[0-9a-fA-F]{3,8}\b", block):
                inline.append((str(path.relative_to(WEB)), hex_colour.lower()))
    assert inline, "no inline SVG colours found"
    bad = sorted({f"{name}: {value}" for name, value in inline if value not in PALETTE})
    assert not bad, "Inline SVG colours outside the palette:\n" + "\n".join(bad[:20])
