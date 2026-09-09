"""Local audio preparation. READY describes prepared data, never match analysis."""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys
import uuid
import time

from .clock import source_window
from .identity import anchor_reference, build_speaker_map, recommend_segments
from .media import decode_audio, digest_file, fingerprint, run, tool_path, write_clip

__all__ = ["capabilities", "prepare_audio", "build_speaker_map", "recommend_segments", "anchor_reference"]
VERSION = "audio-prep.v1"


def _package(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def capabilities(project_root: Path, config: dict | None = None) -> dict:
    config = config or {}
    result = {"runtime_python": sys.executable, "source_media_upload": False,
              "runtime_downloads": False, "inference_tested": False, "stages": {}}
    for name in ("ffmpeg", "ffprobe"):
        path = tool_path(name, project_root, config)
        entry = {"path": path, "status": "UNAVAILABLE"}
        if path:
            try:
                entry.update(status="AVAILABLE", version=run([path, "-version"]).splitlines()[0])
            except Exception as exc:
                entry["error"] = str(exc)
        result[name] = entry
    for stage, package, key in (("asr", "faster-whisper", "asr_model_path"),
                                ("diarization", "pyannote.audio", "diarization_model_path")):
        package_version = _package(package)
        model = config.get(key)
        reasons = []
        if not package_version:
            reasons.append("DEPENDENCY_NOT_INSTALLED")
        if not model:
            reasons.append("LOCAL_MODEL_PATH_NOT_CONFIGURED")
        elif not Path(model).is_dir():
            reasons.append("LOCAL_MODEL_DIRECTORY_UNAVAILABLE")
        result["stages"][stage] = {"status": "AVAILABLE_UNTESTED" if not reasons else "UNAVAILABLE",
                                     "package": package, "package_version": package_version,
                                     "model_path": model, "gaps": reasons}
    result["stages"]["speaker_inference"] = {"status": "CANDIDATE_POLICY_ONLY", "acceptance_status": "UNVALIDATED"}
    return result


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def combine_segments(asr, turns, clock, namespace, source, stream_index, evidence_version, acoustic_version):
    """Align text once; regular diarization preserves every overlapping voice."""
    duration = clock["sample_count"]/clock["sample_rate"]
    # A voice reference is a continuous diarized turn, not each ASR timestamp
    # fragment. Cutting at every subtitle start/end destroys otherwise useful
    # 2-8s references. Regular diarization alone owns active voice boundaries.
    boundaries = {0.0, duration}
    for t in turns:
        boundaries.update((max(0, min(duration, t["start"])), max(0, min(duration, t["end"]))))
    for row in asr:
        for timestamp in (row["start"], row["end"]):
            if not any(t["start"] < timestamp < t["end"] for t in turns):
                boundaries.add(max(0, min(duration, timestamp)))
    words = [w for row in asr for w in row.get("words", [])]
    initial_boundaries = sorted(boundaries)
    for start, end in zip(initial_boundaries, initial_boundaries[1:]):
        speakers = {t["speaker"] for t in turns if t["start"] <= (start+end)/2 < t["end"]}
        if len(speakers) != 1:
            continue
        cursor = start
        while end-cursor > 8:
            # Prefer a complete ASR utterance; otherwise use an observed word
            # end. Without either boundary, retain a long unaligned turn rather
            # than inventing a supposedly clean sample by cutting a word.
            ends = [r["end"] for r in asr if cursor+2 <= r["end"] <= cursor+8]
            if not ends:
                ends = [w["end"] for w in words if cursor+2 <= w["end"] <= cursor+8]
            if not ends:
                break
            cursor = max(ends)
            boundaries.add(cursor)
    boundaries = sorted(boundaries)
    acoustic_version = _digest([acoustic_version, "voice-turn-alignment.v2"])
    result = []
    for start, end in zip(boundaries, boundaries[1:]):
        if end <= start:
            continue
        midpoint = (start+end)/2
        speakers = sorted({t["speaker"] for t in turns if t["start"] <= midpoint < t["end"]})
        overlapping_rows = [r for r in asr if max(start, r["start"]) < min(end, r["end"])]
        if not speakers and not overlapping_rows:
            continue
        own_words = [w for w in words if start <= (w["start"]+w["end"])/2 < end]
        text = "".join(w["word"] for w in own_words)
        # Without words a sentence belongs only to its midpoint interval, never
        # duplicate mixed text among speakers or fabricate word-level timing.
        unaligned_owned = [row for row in overlapping_rows if not row.get("words") and
                           start <= (row["start"]+row["end"])/2 < end]
        for row in unaligned_owned:
            text += row["text"]
        text_parts = [*own_words, *unaligned_owned]
        text_bounded = all(part["start"] >= start and part["end"] <= end for part in text_parts)
        text_window = source_window(clock, max(0, min(part["start"] for part in text_parts)),
                                    min(duration, max(part["end"] for part in text_parts)))[0] if text_parts else None
        window, missing = source_window(clock, start, end)
        overlap = len(speakers) > 1
        single = len(speakers) == 1
        seg_id = f"{namespace}-seg-{len(result):06d}"
        result.append({"segment_id": seg_id, "source_id": source["source_id"], "stream_index": stream_index,
                       "source_fingerprint": source["fingerprint"], "source_window_ms": window,
                       "model_window_s": [start, end], "text_raw": text, "text_status": "ASR_UNVERIFIED" if text else "NOT_TRANSCRIBED",
                       "text_owner": f"{namespace}:{speakers[0]}" if single and text and text_bounded else None,
                       "text_source_window_ms": text_window,
                       "text_alignment_status": "BOUNDED_TO_SEGMENT" if text_bounded else "CROSSES_DIARIZATION_BOUNDARY",
                       "cluster_id": f"{namespace}:{speakers[0]}" if single else None,
                       "cluster_ids": [f"{namespace}:{s}" for s in speakers], "overlap": overlap,
                       "source_types": ["UNKNOWN"], "evidence_version": evidence_version,
                       "acoustic_version": acoustic_version, "segmentation_policy_version": "voice-turn-alignment.v2",
                       "quality": {"single_speaker": single, "missing_source": missing,
                                   "severe_masking": False, "masking_assessed": False,
                                   "reference_eligible": single and not missing and 2 <= end-start <= 8,
                                   "quality_status": "STRUCTURAL_CANDIDATE_REQUIRES_LISTENING"}})
    return result


def prepare_audio(sources: list[dict], selections: list[dict], output_dir: Path,
                  config: dict | None = None, progress=None) -> dict:
    config = dict(config or {})
    project_root = Path(config.get("project_root", Path(__file__).resolve().parents[2])).resolve()
    # parents[2] is package's repository root (speech -> valorant_prep -> project).
    output_dir = Path(output_dir).resolve()
    work_root = project_root / "work" / "vod-runs"
    if not output_dir.is_relative_to(work_root.resolve()):
        raise ValueError("AUDIO_OUTPUT_OUTSIDE_IGNORED_WORK_ROOT")
    output_dir.mkdir(parents=True, exist_ok=True)
    attempt = output_dir / ("audio-attempt-" + uuid.uuid4().hex)
    attempt.mkdir()
    cap = capabilities(project_root, config)
    from .checkpoints import Checkpoints, decode_key, asr_key
    from .adapters import model_identity
    checkpoints = Checkpoints(output_dir.parent / "stage-cache", work_root)
    gaps, entries, segments = [], [], []
    def gap(stage, code, source_id=None, detail=None):
        item = {"stage": stage, "code": code, "source_id": source_id}
        if detail:
            item["detail"] = detail
        gaps.append(item)
    if not selections:
        gap("selection", "NO_AUDIO_STREAM_EXPLICITLY_SELECTED")
    by_id = {s["source_id"]: s for s in sources}
    selected_ids = set()
    for ordinal, selected in enumerate(selections):
        source_id, stream_index = selected.get("source_id"), selected.get("stream_index")
        key = (source_id, stream_index)
        if key in selected_ids:
            gap("selection", "DUPLICATE_STREAM_SELECTION", source_id)
            continue
        selected_ids.add(key)
        source = by_id.get(source_id)
        if source is None or not isinstance(stream_index, int) or isinstance(stream_index, bool):
            gap("selection", "INVALID_EXPLICIT_SELECTION", source_id)
            continue
        track_dir = attempt / f"track-{ordinal:03d}"
        track_dir.mkdir()
        if progress:
            progress({"stage": "decode", "source_id": source_id, "stream_index": stream_index})
        if any(cap[name]["status"] != "AVAILABLE" for name in ("ffmpeg", "ffprobe")):
            gap("decode", "FFMPEG_OR_FFPROBE_UNAVAILABLE", source_id)
            continue
        source_path = Path(source["path"]).resolve()
        if source_path.is_relative_to(project_root) and not (config.get("allow_synthetic_sources") and source.get("synthetic_fixture") is True):
            gap("source", "SOURCE_MUST_BE_EXTERNAL", source_id)
            continue
        try:
            if fingerprint(source["path"]) != source["fingerprint"]:
                raise ValueError("SOURCE_FINGERPRINT_CHANGED")
            decode_id = decode_key(source, stream_index, cap)
            decoded = checkpoints.load("decode", decode_id)
            if decoded is None:
                decoded = decode_audio(source, stream_index, track_dir, cap["ffmpeg"]["path"], cap["ffprobe"]["path"])
                checkpoints.save("decode", decode_id, decoded, [a["path"] for a in decoded["artifacts"]])
            elif progress:
                progress({"stage": "decode_reused", "source_id": source_id})
        except Exception as exc:
            gap("decode", "AUDIO_DECODE_OR_CLOCK_FAILED", source_id, str(exc))
            continue
        entries.append(decoded)
        decoded["tool_versions"] = {name: cap[name]["version"] for name in ("ffmpeg", "ffprobe")}
        evidence_version = _digest([VERSION, source["fingerprint"], stream_index, decoded["clock"], decoded["tool_versions"]])
        decoded["evidence_version"] = evidence_version
        missing = [s for s in decoded["clock"]["spans"] if s["kind"] != "DECODED"]
        if missing:
            gap("clock", "MISSING_SOURCE_INTERVALS_ZERO_FILLED", source_id)
        asr, turns, exclusive = [], [], []
        from .adapters import offline_environment, transcribe, diarize, embed_segments, release_pipeline, configure_acceleration
        offline_environment(track_dir / "cache")
        configure_acceleration(config)
        duration = decoded["clock"]["model_sample_count"]/16000
        decoded["stage_timings_s"] = {}
        for reason in cap["stages"]["asr"]["gaps"]:
            gap("asr", reason, source_id)
        if not cap["stages"]["asr"]["gaps"]:
            try:
                started = time.perf_counter()
                asr_config = dict(config, device=config.get("asr_device", config.get("device", "cpu")))
                model = model_identity(config["asr_model_path"], "faster-whisper")
                asr_id = asr_key(decode_id, model, asr_config)
                cached = checkpoints.load("asr", asr_id)
                if cached is not None:
                    asr, decoded["asr_model"] = cached["rows"], cached["model"]
                    decoded["asr_reused"] = True
                    if progress:
                        progress({"stage": "asr_reused", "source_id": source_id, "utterances": len(asr)})
                else:
                    asr, decoded["asr_model"] = transcribe(decoded["model_audio_path"], duration, asr_config, progress)
                    checkpoints.save("asr", asr_id, {"rows": asr, "model": decoded["asr_model"]})
                decoded["stage_timings_s"]["asr"] = round(time.perf_counter()-started, 3)
                decoded["asr_status"] = "COMPLETED_UNREVIEWED"
                (track_dir / "asr-raw.json").write_text(json.dumps(asr, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as exc:
                gap("asr", "LOCAL_ASR_FAILED", source_id, f"{type(exc).__name__}: {exc}")
        pipeline = None
        for reason in cap["stages"]["diarization"]["gaps"]:
            gap("diarization", reason, source_id)
        if not cap["stages"]["diarization"]["gaps"]:
            try:
                if progress:
                    progress({"stage": "diarization", "source_id": source_id})
                started = time.perf_counter()
                diar_config = dict(config, device=config.get("diarization_device", config.get("device", "cpu")))
                turns, exclusive, decoded["diarization_model"], pipeline = diarize(decoded["model_audio_path"], diar_config, progress)
                decoded["stage_timings_s"]["diarization"] = round(time.perf_counter()-started, 3)
                decoded["diarization_status"] = "COMPLETED_UNREVIEWED"
                (track_dir / "diarization.json").write_text(json.dumps({"regular": turns, "exclusive_alignment_only": exclusive}, indent=2), encoding="utf-8")
            except Exception as exc:
                gap("diarization", "LOCAL_DIARIZATION_FAILED", source_id, f"{type(exc).__name__}: {exc}")
        acoustic_version = _digest([evidence_version, decoded.get("diarization_model"), VERSION])
        namespace = f"{attempt.name}-{ordinal:03d}"
        produced = combine_segments(asr, turns, decoded["clock"], namespace, source, stream_index, evidence_version, acoustic_version)
        if pipeline is not None:
            try:
                if progress:
                    progress({"stage": "embeddings", "source_id": source_id})
                embed_segments(decoded["model_audio_path"], produced, pipeline, decoded["diarization_model"])
                decoded["embedding_status"] = "COMPLETED_UNREVIEWED"
            except Exception as exc:
                gap("embeddings", "LOCAL_EMBEDDING_FAILED", source_id, f"{type(exc).__name__}: {exc}")
            finally:
                release_pipeline(pipeline)
                pipeline = None
        else:
            gap("embeddings", "DIARIZATION_BACKEND_UNAVAILABLE", source_id)
        for segment in produced:
            start, end = segment["model_window_s"]
            # All bounded cards use original channels; listening never silently
            # switches to mono or denoised/separated media.
            if 0 < end-start <= 12:
                clip = track_dir / (segment["segment_id"] + ".wav")
                write_clip(decoded["original_channels_path"], clip, start, end)
                segment["clip_path"] = str(clip)
                segment["clip_sha256"] = digest_file(clip)
        if source["fingerprint"] != fingerprint(source["path"]):
            gap("source", "SOURCE_CHANGED_DURING_INFERENCE", source_id)
            entries.remove(decoded)
            continue
        segments.extend(produced)
    for source in sources:
        if not any(sid == source["source_id"] for sid, _ in selected_ids):
            gap("selection", "SOURCE_AUDIO_NOT_SELECTED", source["source_id"])
    manifest = {"schema": "valorant-audio-manifest.v1", "version": VERSION, "attempt_id": attempt.name,
                "attempt_dir": str(attempt), "sources": entries, "capabilities": cap, "gaps": gaps,
                "source_media_upload": False, "external_publication": False,
                "timing_acceptance": "SYNTHETIC_TESTS_ONLY_REAL_AV_SYNC_UNVERIFIED",
                "identity_policy_acceptance": "UNVALIDATED", "analysis_status": "NOT_STARTED"}
    result = {"audio_manifest": manifest, "segments": segments, "status": "WITH_GAPS" if gaps else "READY", "gaps": gaps}
    (attempt / "audio-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (attempt / "speech-segments.jsonl").write_text("".join(json.dumps(s, ensure_ascii=False)+"\n" for s in segments), encoding="utf-8")
    return result
