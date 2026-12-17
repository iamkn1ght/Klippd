"""Highlight detection over a timed transcript.

The first release uses a deterministic heuristic scorer. It improves
completeness and boundaries; it does not claim to predict virality. The
``HighlightAnalyzer`` contract allows an LLM adapter to replace it later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SENTENCE_END = re.compile(r"[.!?…][\"')\]]*$")
HOOK_WORDS = (
    "because", "but", "how", "why", "what", "never", "always", "most",
    "best", "worst", "secret", "mistake", "learn", "money", "first",
    "actually", "really", "important", "here", "truth", "wrong", "key",
)


@dataclass
class Candidate:
    start_ms: int
    end_ms: int
    title: str
    rationale: str
    transcript_excerpt: str
    score: float
    factors: dict[str, float] = field(default_factory=dict)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def _ends_sentence(text: str) -> bool:
    return bool(SENTENCE_END.search(text.strip()))


def _title_from(text: str) -> str:
    words = re.sub(r"\s+", " ", text.strip()).split(" ")
    title = " ".join(words[:9]).strip(" ,.;:!?-")
    if len(words) > 9:
        title += "…"
    if not title:
        return "Untitled clip"
    return title[0].upper() + title[1:]


class HighlightAnalyzer:
    """Heuristic, deterministic highlight detection."""

    def analyse(
        self,
        segments: list[dict],
        *,
        target_clips: int = 8,
        min_ms: int = 15_000,
        max_ms: int = 60_000,
    ) -> tuple[list[Candidate], str | None]:
        units = self._units(segments)
        if not units:
            return [], "The transcript has no usable speech segments."

        ideal = min(max_ms, max(min_ms + 5_000, 30_000))
        windows = self._windows(units, min_ms=min_ms, max_ms=max_ms, ideal_ms=ideal)
        if not windows:
            return [], (
                "No window fits the duration limits. "
                f"The transcript is shorter than the minimum of {min_ms // 1000}s."
            )

        scored = [self._score(window, ideal) for window in windows]
        scored.sort(key=lambda item: item.score, reverse=True)

        selected: list[Candidate] = []
        for candidate in scored:
            if len(selected) >= target_clips:
                break
            if any(self._overlaps(candidate, other) for other in selected):
                continue
            selected.append(candidate)

        selected.sort(key=lambda item: item.start_ms)
        if not selected:
            return [], "No candidate clips could be selected."
        note = None
        if len(selected) < target_clips:
            note = (
                f"Only {len(selected)} clip candidates met the quality bar out of "
                f"{target_clips} requested. The source did not contain enough clean material."
            )
        return selected, note

    # -- internals ---------------------------------------------------------
    def _units(self, segments: list[dict]) -> list[dict]:
        units: list[dict] = []
        buffer: dict | None = None
        for segment in sorted(segments, key=lambda item: int(item["start_ms"])):
            text = str(segment.get("text", "")).strip()
            if not text:
                continue
            start = int(segment["start_ms"])
            end = max(start + 200, int(segment["end_ms"]))
            if buffer is None:
                buffer = {"start_ms": start, "end_ms": end, "text": text}
            else:
                gap = start - buffer["end_ms"]
                if gap > 1500:
                    if (buffer["end_ms"] - buffer["start_ms"]) >= 500:
                        units.append(buffer)
                    buffer = {"start_ms": start, "end_ms": end, "text": text}
                else:
                    buffer["end_ms"] = end
                    buffer["text"] = f"{buffer['text']} {text}".strip()
            if _ends_sentence(buffer["text"]):
                units.append(buffer)
                buffer = None
        if buffer is not None:
            units.append(buffer)
        return units

    def _windows(self, units: list[dict], *, min_ms: int, max_ms: int, ideal_ms: int) -> list[dict]:
        windows: list[dict] = []
        count = len(units)
        for index in range(count):
            start = units[index]["start_ms"]
            text_parts: list[str] = []
            for end_index in range(index, count):
                unit = units[end_index]
                duration = unit["end_ms"] - start
                if duration > max_ms:
                    break
                text_parts.append(unit["text"])
                if duration < min_ms:
                    continue
                # Prefer a window that closes on a sentence and passes the ideal point.
                if duration >= ideal_ms or _ends_sentence(unit["text"]):
                    windows.append(
                        {
                            "start_ms": start,
                            "end_ms": unit["end_ms"],
                            "text": " ".join(text_parts).strip(),
                            "complete_end": _ends_sentence(unit["text"]),
                            "complete_start": index == 0 or _ends_sentence(units[index - 1]["text"]),
                            "unit_count": end_index - index + 1,
                        }
                    )
        return windows

    def _score(self, window: dict, ideal_ms: int) -> Candidate:
        duration = window["end_ms"] - window["start_ms"]
        duration_fit = max(0.0, 1.0 - abs(duration - ideal_ms) / ideal_ms)

        words = window["text"].split()
        word_count = max(1, len(words))
        hook_hits = sum(1 for word in words if word.lower().strip(",.!?;:\"'") in HOOK_WORDS)
        hook_density = min(1.0, (hook_hits / word_count) * 18)

        seconds = max(1.0, duration / 1000)
        rate = word_count / seconds
        rate_fit = 1.0 if 2.0 <= rate <= 4.5 else max(0.0, 1.0 - abs(rate - 3.2) / 4.0)

        boundary = (1.0 if window["complete_start"] else 0.6) * 0.5 + (
            1.0 if window["complete_end"] else 0.55
        ) * 0.5

        score = round(
            duration_fit * 0.32 + hook_density * 0.26 + rate_fit * 0.14 + boundary * 0.28,
            4,
        )

        reasons = []
        reasons.append("starts on a complete thought" if window["complete_start"] else "starts mid-thought")
        reasons.append("ends on a complete sentence" if window["complete_end"] else "ends mid-sentence")
        reasons.append(f"{duration // 1000}s duration")
        if hook_hits:
            reasons.append(f"{hook_hits} attention or explanatory phrase(s)")

        excerpt = window["text"]
        if len(excerpt) > 600:
            excerpt = excerpt[:597].rstrip() + "..."

        return Candidate(
            start_ms=window["start_ms"],
            end_ms=window["end_ms"],
            title=_title_from(window["text"]),
            rationale="; ".join(reasons[:4]),
            transcript_excerpt=excerpt,
            score=score,
            factors={
                "duration_fit": round(duration_fit, 3),
                "hook_density": round(hook_density, 3),
                "speech_rate_fit": round(rate_fit, 3),
                "boundary": round(boundary, 3),
            },
        )

    def _overlaps(self, first: Candidate, second: Candidate) -> bool:
        overlap = min(first.end_ms, second.end_ms) - max(first.start_ms, second.start_ms)
        if overlap <= 0:
            return False
        shorter = min(first.duration_ms, second.duration_ms)
        return overlap / max(1, shorter) > 0.15


_override: HighlightAnalyzer | None = None


def set_analyzer(analyzer: HighlightAnalyzer | None) -> None:
    global _override
    _override = analyzer


def get_analyzer() -> HighlightAnalyzer:
    return _override or HighlightAnalyzer()
