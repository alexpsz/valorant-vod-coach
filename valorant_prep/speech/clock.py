"""A decoded sample clock, explicitly preserving missing source intervals."""
from __future__ import annotations

import math


def build_clock(frames: list[dict], sample_rate: int, presentation_origin_ms: float = 0) -> dict:
    if not frames or sample_rate <= 0:
        raise ValueError("CLOCK_NO_DECODED_FRAMES")
    origin = float(frames[0]["pts_ms"]) - presentation_origin_ms
    if not math.isfinite(origin):
        raise ValueError("CLOCK_NONFINITE_PTS")
    cursor = 0
    spans, operations = [], []
    # Containers such as Matroska quantize PTS to a millisecond. Do not turn
    # rounding jitter into missing audio or trim real samples.
    tolerance = max(1, math.ceil(sample_rate / 1000))
    for frame in frames:
        pts = float(frame["pts_ms"]) - presentation_origin_ms
        count = int(frame["samples"])
        if not math.isfinite(pts) or count <= 0:
            raise ValueError("CLOCK_INVALID_FRAME")
        target = round((pts - origin) * sample_rate / 1000)
        gap = target - cursor
        if gap < -tolerance:
            # Ambiguous overlapping/nonmonotonic timestamps are not repaired by
            # silently discarding samples. Decode can be retried after inspection.
            raise ValueError("CLOCK_BACKWARD_OR_OVERLAPPING_PTS")
        fill = gap if gap > tolerance else 0
        if fill:
            spans.append({"sample_start": cursor, "sample_end": cursor + fill,
                          "kind": "MISSING_SOURCE_ZERO_FILL"})
            cursor += fill
        operations.append({"fill_samples": fill, "decoded_samples": count})
        if spans and spans[-1]["kind"] == "DECODED" and spans[-1]["sample_end"] == cursor:
            spans[-1]["sample_end"] += count
        else:
            spans.append({"sample_start": cursor, "sample_end": cursor + count, "kind": "DECODED"})
        cursor += count
    return {"schema": "sample-source-clock.v1", "sample_rate": sample_rate,
            "origin_source_ms": origin, "presentation_origin_pts_ms": presentation_origin_ms,
            "sample_count": cursor, "spans": spans, "operations": operations,
            "pts_quantization_tolerance_ms": 1, "silence_removed": False}


def sample_to_source_ms(clock: dict, sample: int | float, sample_rate: int | None = None) -> float:
    rate = sample_rate or clock["sample_rate"]
    if not math.isfinite(sample) or rate <= 0 or sample < 0:
        raise ValueError("CLOCK_INVALID_SAMPLE")
    if sample / rate > clock["sample_count"] / clock["sample_rate"] + 1 / rate:
        raise ValueError("CLOCK_SAMPLE_OUT_OF_RANGE")
    return clock["origin_source_ms"] + sample * 1000 / rate


def source_window(clock: dict, start_s: float, end_s: float) -> tuple[list[float], bool]:
    if not math.isfinite(start_s) or not math.isfinite(end_s) or start_s < 0 or end_s <= start_s:
        raise ValueError("CLOCK_INVALID_WINDOW")
    rate = clock["sample_rate"]
    start, end = start_s * rate, end_s * rate
    window = [sample_to_source_ms(clock, start), sample_to_source_ms(clock, end)]
    missing = any(span["kind"] != "DECODED" and
                  max(start, span["sample_start"]) < min(end, span["sample_end"])
                  for span in clock["spans"])
    return window, missing


def chunk_windows(duration_s: float, core_s: float = 60, context_s: float = 2) -> list[dict]:
    if duration_s < 0 or core_s <= 0 or context_s < 0:
        raise ValueError("INVALID_ASR_CHUNK_CONFIG")
    result = []
    start = 0.0
    while start < duration_s:
        end = min(duration_s, start + core_s)
        result.append({"core": [start, end], "read": [max(0, start-context_s), min(duration_s, end+context_s)]})
        start = end
    return result


def owns_word(chunk: dict, start: float, end: float, final: bool = False) -> bool:
    """Assign every word to one core by midpoint, retaining context for decoding."""
    midpoint = (start + end) / 2
    lo, hi = chunk["core"]
    return lo <= midpoint < hi or (final and lo <= midpoint <= hi)
