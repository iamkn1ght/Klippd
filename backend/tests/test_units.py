"""Unit tests for the analyzer, the token cipher and approval safeguards."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.providers.analysis import HighlightAnalyzer
from app.security import TokenCipher, create_token, decode_token, hash_password, verify_password


def test_password_hashing():
    stored = hash_password("correct-horse")
    assert stored.startswith("scrypt$")
    assert verify_password("correct-horse", stored)
    assert not verify_password("wrong-horse", stored)


def test_token_signature_and_expiry():
    secret = "unit-test-secret-key-0123456789abcdef"
    token = create_token("user-1", secret, ttl_seconds=60)
    payload = decode_token(token, secret)
    assert payload["sub"] == "user-1"

    with pytest.raises(Exception):
        decode_token(token + "x", secret)

    expired = create_token("user-1", secret, ttl_seconds=-1)
    with pytest.raises(Exception):
        decode_token(expired, secret)


def test_token_cipher_roundtrip_and_tamper():
    cipher = TokenCipher("unit-test-secret-key-0123456789abcdef")
    secret_value = "provider-access-token"
    encrypted = cipher.encrypt(secret_value)
    assert secret_value not in encrypted
    assert cipher.decrypt(encrypted) == secret_value

    tampered = encrypted[:-2] + ("AA" if encrypted[-2:] != "AA" else "BB")
    with pytest.raises(ValueError):
        cipher.decrypt(tampered)

    other = TokenCipher("another-secret-key-0123456789abcdefgh")
    with pytest.raises(ValueError):
        other.decrypt(encrypted)


def _segments(count: int, seconds: float = 1.5) -> list[dict]:
    texts = [
        "Here is the main point, and it matters because it is simple.",
        "Most people get this wrong in the first week of a project.",
        "The best fix is to write down one clear sentence about the goal.",
        "That is how you keep a team aligned when the work gets hard.",
        "Never add a feature that nobody asked for in the first place.",
        "Measure what people do, not what they say they will do.",
        "Today we covered the idea, the mistake and the simple fix.",
        "Thank you for listening, and see you in the next lesson.",
    ]
    segments = []
    start = 0
    for index in range(count):
        duration = int(seconds * 1000)
        segments.append(
            {
                "start_ms": start,
                "end_ms": start + duration,
                "text": texts[index % len(texts)],
            }
        )
        start += duration + 100
    return segments


def test_analyzer_returns_bounded_complete_candidates():
    analyzer = HighlightAnalyzer()
    candidates, note = analyzer.analyse(
        _segments(8, 1.5), target_clips=4, min_ms=5_000, max_ms=9_000
    )
    assert candidates
    assert len(candidates) <= 4
    assert note is None or "quality bar" in note
    for candidate in candidates:
        assert 5_000 <= candidate.duration_ms <= 9_000
        assert candidate.title
        assert candidate.rationale
        assert candidate.score > 0


def test_analyzer_does_not_force_a_quota():
    analyzer = HighlightAnalyzer()
    candidates, note = analyzer.analyse(_segments(3, 1.0), target_clips=8, min_ms=5_000, max_ms=60_000)
    assert len(candidates) < 8
    assert note is not None


def test_analyzer_handles_empty_transcript():
    analyzer = HighlightAnalyzer()
    candidates, note = analyzer.analyse([], target_clips=8)
    assert candidates == []
    assert note


def test_analyzer_limits_overlap():
    analyzer = HighlightAnalyzer()
    candidates, _ = analyzer.analyse(_segments(10, 1.5), target_clips=5, min_ms=5_000, max_ms=9_000)
    ordered = sorted(candidates, key=lambda item: item.start_ms)
    for first, second in zip(ordered, ordered[1:]):
        assert second.start_ms >= first.end_ms - 1500


@pytest.mark.parametrize("count", [0, 1, 5])
def test_analyzer_short_input(count):
    analyzer = HighlightAnalyzer()
    candidates, note = analyzer.analyse(_segments(count), target_clips=3, min_ms=6_000, max_ms=9_000)
    if count == 0:
        assert candidates == []
        assert note
