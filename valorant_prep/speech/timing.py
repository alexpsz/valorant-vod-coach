"""Segment-local listening checks and sample-rounded playback coordinates.

This module performs no media IO. Callers must verify the registered source on
disk before accepting a new human check. A check never calibrates another
segment or changes the decoded source clock.
"""
from __future__ import annotations

import copy
import math
import uuid

from ..contracts import PrepError, now
from .identity import anchor_reference

VERIFICATION_SCOPE = "THIS_SEGMENT"


def _window(value, *, nonnegative=False):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in value):
        return None
    if value[1] <= value[0] or (nonnegative and value[0] < 0):
        return None
    return list(value)


def _sample_rate(stream):
    value = stream.get("sample_rate")
    if isinstance(value, bool):
        return None
    try:
        rate = int(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return rate if rate > 0 and str(value) == str(rate) else None


def _binding(segment, timing):
    """Include the actual listening derivative, not only its segment label."""
    return {"anchor_reference": copy.deepcopy(anchor_reference(segment)),
            "model_window_s": copy.deepcopy(timing["model_window_s"]),
            "text_source_window_ms": copy.deepcopy(timing["text_source_window_ms"]),
            "clip_sha256": segment.get("clip_sha256"),
            "sample_rate": timing["sample_rate"],
            "clip_source_window_ms": copy.deepcopy(timing["clip_source_window_ms"])}


def timing_for_segment(segment, sources, checks=()):
    """Return source/player coordinates and the latest check for this segment.

    ``sources`` is the current registered source list, including explicit stream
    metadata. It is not the decoded audio-manifest source list. Checks are in
    append order; an older matching check never overrides a newer stale one.
    ``clip_duration_s`` is sample-rounded, matching ``media.write_clip``.
    """
    result = {"segment_id": segment.get("segment_id"),
              "source_id": segment.get("source_id"),
              "stream_index": segment.get("stream_index"),
              "source_window_ms": copy.deepcopy(segment.get("source_window_ms")),
              "model_window_s": copy.deepcopy(segment.get("model_window_s")),
              "text_source_window_ms": copy.deepcopy(segment.get("text_source_window_ms")),
              "clip_duration_s": None, "clip_source_window_ms": None,
              "sample_rate": None, "rounding_tolerance_ms": None,
              "status": "UNAVAILABLE", "reason": None,
              "verification_scope": VERIFICATION_SCOPE, "current_check": None,
              "whole_source_sync_verified": False,
              "requires_other_source_windows": True}

    def stop(status, reason):
        result.update(status=status, reason=reason)
        return result

    matching = [s for s in sources if s.get("source_id") == segment.get("source_id")]
    if len(matching) != 1:
        return stop("UNAVAILABLE", "SOURCE_NOT_FOUND_OR_AMBIGUOUS")
    source = matching[0]
    if not segment.get("source_fingerprint") or source.get("fingerprint") != segment["source_fingerprint"]:
        return stop("STALE", "SOURCE_FINGERPRINT_CHANGED")
    if not segment.get("segment_id") or not segment.get("evidence_version"):
        return stop("UNAVAILABLE", "SEGMENT_EVIDENCE_IDENTITY_MISSING")
    index = segment.get("stream_index")
    streams = [s for s in source.get("streams", [])
               if type(index) is int and s.get("index") == index and s.get("codec_type") == "audio"]
    if len(streams) != 1:
        return stop("UNAVAILABLE", "EXPLICIT_AUDIO_STREAM_UNAVAILABLE")
    rate = _sample_rate(streams[0])
    if rate is None:
        return stop("UNAVAILABLE", "AUDIO_SAMPLE_RATE_UNAVAILABLE")
    src = _window(segment.get("source_window_ms"))
    model = _window(segment.get("model_window_s"), nonnegative=True)
    text = segment.get("text_source_window_ms")
    if src is None or model is None or (text is not None and _window(text) is None):
        return stop("UNAVAILABLE", "INVALID_SEGMENT_TIME_WINDOW")
    # Quantization tolerates source PTS rounding; it is not an AV-sync threshold.
    tolerance = 1 + 1000 / rate
    result.update(sample_rate=rate, rounding_tolerance_ms=tolerance)
    if abs((src[1] - src[0]) - (model[1] - model[0]) * 1000) > tolerance:
        return stop("ISSUE", "SOURCE_MODEL_DURATION_MISMATCH")
    first, last = round(model[0] * rate), round(model[1] * rate)
    if last <= first:
        return stop("UNAVAILABLE", "EMPTY_ROUNDED_CLIP")
    origin = src[0] - model[0] * 1000
    result.update(clip_duration_s=(last - first) / rate,
                  clip_source_window_ms=[origin + first * 1000 / rate, origin + last * 1000 / rate],
                  text_extends_beyond_clip=bool(text and
                      (text[0] < src[0] - tolerance or text[1] > src[1] + tolerance)))
    if not segment.get("clip_path") or not segment.get("clip_sha256"):
        return stop("UNAVAILABLE", "LISTENING_CLIP_UNAVAILABLE")
    if segment.get("quality", {}).get("missing_source"):
        return stop("ISSUE", "MISSING_SOURCE_AUDIO_IN_WINDOW")
    relevant = [c for c in checks if isinstance(c, dict) and c.get("segment_id") == segment["segment_id"]]
    if not relevant:
        return stop("UNVERIFIED", "NO_HUMAN_CHECK_FOR_THIS_SEGMENT")
    check = relevant[-1]
    binding = _binding(segment, result)
    if (check.get("verification_scope") != VERIFICATION_SCOPE or
            check.get("status") not in {"MATCHED", "MISMATCH"} or
            any(check.get(key) != value for key, value in binding.items())):
        return stop("STALE", "CHECK_EVIDENCE_OR_TIMING_CHANGED")
    result["current_check"] = copy.deepcopy(check)
    return stop("USER_CHECKED" if check["status"] == "MATCHED" else "ISSUE",
                "USER_CHECKED_THIS_SEGMENT_ONLY" if check["status"] == "MATCHED" else "USER_REPORTED_TIMING_MISMATCH")


def clip_seconds_to_source_ms(timing, seconds):
    """Map local clip playback time to the source clock without global offsets."""
    duration = timing.get("clip_duration_s")
    window = _window(timing.get("clip_source_window_ms"))
    if duration is None or window is None or timing.get("status") in {"STALE", "UNAVAILABLE"}:
        raise PrepError("TIMING_MAPPING_UNAVAILABLE", "当前片段没有可用的源时间映射。", 409)
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or
            not math.isfinite(seconds) or seconds < 0 or seconds > duration):
        raise PrepError("CLIP_TIME_OUT_OF_RANGE", "播放时间必须在当前片段内。")
    return window[0] + seconds * 1000


def validate_timing_check(body, segment, sources):
    """Construct an append-only human check after caller-side source verification.

    The caller owns persistence/revision checks. This function neither saves the
    record nor applies an offset. It rejects source-wide scope and timing edits.
    """
    allowed = {"segment_id", "status", "note", "expected_revision"}
    if not isinstance(body, dict) or set(body) - allowed:
        raise PrepError("INVALID_TIMING_CHECK", "时间核对仅接受片段、核对结果和备注。")
    if body.get("segment_id") != segment.get("segment_id") or not segment.get("segment_id"):
        raise PrepError("TIMING_SEGMENT_MISMATCH", "时间核对必须属于当前片段。", 409)
    if body.get("status") not in {"MATCHED", "MISMATCH"}:
        raise PrepError("INVALID_TIMING_STATUS", "请选择本段对应，或本段存在时间问题。")
    note = body.get("note", "")
    if not isinstance(note, str) or len(note) > 2000:
        raise PrepError("INVALID_TIMING_NOTE", "核对备注应为不超过 2000 字的文字。")
    timing = timing_for_segment(segment, sources)
    if timing["status"] in {"STALE", "UNAVAILABLE"}:
        raise PrepError("TIMING_CHECK_UNAVAILABLE", "源或片段证据已变化，或缺少可播放片段，无法记录本次核对。", 409)
    if timing["status"] == "ISSUE":
        raise PrepError("TIMING_EVIDENCE_ISSUE", "片段时钟或源音频存在缺口，请先处理证据问题。", 409)
    return {"check_id": "timing-" + uuid.uuid4().hex[:16], "created_at": now(),
            "segment_id": segment["segment_id"], "status": body["status"], "note": note,
            "verification_scope": VERIFICATION_SCOPE,
            "whole_source_sync_verified": False, "requires_other_source_windows": True,
            **_binding(segment, timing)}
