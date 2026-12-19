"""Draft legal pages are served, show DRAFT, and use the in-site contact page."""

from __future__ import annotations

import re

import pytest


@pytest.mark.parametrize(
    ("path", "title"),
    [
        ("/terms", "Terms of Service"),
        ("/privacy", "Privacy Policy"),
        ("/takedown", "Takedown Requests"),
    ],
)
def test_legal_pages_are_drafts_with_contact_page_link(client, path, title):
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert "text/html" in response.headers["content-type"]
    text = response.text
    assert "DRAFT" in text
    assert "/contact" in text
    assert title in text
    assert "mailto:" not in text
    assert "contact@example.com" not in text
    assert "email us" not in text.lower()
    assert "/contact" in text[text.index("<footer>"):]
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)


def test_contact_page_and_script_are_served(client):
    page = client.get("/contact")
    assert page.status_code == 200, page.text
    assert "text/html" in page.headers["content-type"]
    assert "Takedown (copyright or rights)" in page.text
    assert "Privacy (access, export, correction or deletion)" in page.text
    assert "Check a request status" in page.text
    script = client.get("/legal/contact.js")
    assert script.status_code == 200
    # Submitted values are placed with textContent, never as HTML.
    assert "innerHTML" not in script.text
    assert "textContent" in script.text


def test_legal_pages_are_also_static_files(client):
    for path in (
        "/legal/terms.html",
        "/legal/privacy.html",
        "/legal/takedown.html",
        "/legal/contact.html",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "contact@example.com" not in response.text
