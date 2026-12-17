"""Draft legal pages are served and show the DRAFT mark and placeholder contact."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    ("path", "title"),
    [
        ("/terms", "Terms of Service"),
        ("/privacy", "Privacy Policy"),
        ("/takedown", "Takedown Requests"),
    ],
)
def test_legal_pages_are_drafts_with_placeholder_contact(client, path, title):
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert "text/html" in response.headers["content-type"]
    text = response.text
    assert "DRAFT" in text
    assert "contact@example.com" in text
    assert title in text


def test_legal_pages_are_also_static_files(client):
    for path in ("/legal/terms.html", "/legal/privacy.html", "/legal/takedown.html"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "DRAFT" in response.text
