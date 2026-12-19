"""Vercel static config serves web/ with no build step and allows the Render API."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _config_checks(config: dict) -> None:
    assert "rewrites" not in config or all(
        not str(rewrite.get("destination", "")).startswith("/api") for rewrite in config["rewrites"]
    )
    headers = {}
    for entry in config["headers"]:
        for header in entry["headers"]:
            headers.setdefault(entry["source"], {})[header["key"]] = header["value"]
    global_headers = headers["/(.*)"]
    for name in ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Permissions-Policy"):
        assert name in global_headers
    csp = global_headers["Content-Security-Policy"]
    assert "connect-src" in csp and "https://*.onrender.com" in csp
    assert headers["/config.js"]["Cache-Control"].startswith("public, max-age=0")
    assert headers["/app.js"]["Cache-Control"].startswith("public, max-age=3600")
    destinations = {item["source"]: item["destination"] for item in config["rewrites"]}
    assert destinations["/terms"] == "/legal/terms.html"
    assert destinations["/privacy"] == "/legal/privacy.html"
    assert destinations["/takedown"] == "/legal/takedown.html"
    assert destinations["/contact"] == "/legal/contact.html"


def test_vercel_config_is_static_with_security_and_cache_rules():
    config = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))
    assert config["outputDirectory"] == "web"
    assert config["buildCommand"] is None
    assert config["framework"] is None
    _config_checks(config)

    # A Vercel project with Root Directory set to web/ reads web/vercel.json.
    web_config = json.loads((ROOT / "web" / "vercel.json").read_text(encoding="utf-8"))
    assert "outputDirectory" not in web_config
    assert "buildCommand" not in web_config or web_config["buildCommand"] is None
    _config_checks(web_config)


def test_web_config_is_loaded_before_the_app_and_points_to_the_live_api():
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert index.index("/config.js") < index.index("/app.js")
    config = (ROOT / "web" / "config.js").read_text(encoding="utf-8")
    assert 'apiBaseUrl: "https://klippd.onrender.com"' in config
    main = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
    assert "StaticFiles(directory=str(web_dir)" in main
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "window.KLIPPD_CONFIG" in app_js and "API_BASE" in app_js
