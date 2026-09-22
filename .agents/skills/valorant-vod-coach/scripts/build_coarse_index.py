#!/usr/bin/env python3
"""Build a one-second, navigation-only index from actual source frame PTS.

The JPEG nodes are deliberately unsuitable for sub-second mechanics claims.
They locate candidate regions; native-resolution evidence must be extracted by
``extract_evidence.py`` before interpreting timing or motion.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import capability_gate
import media_provenance


SCHEMA_ROW = "valorant-vod-coarse-index-row.v1"
SCHEMA_RESULT = "valorant-media-command-result.v1"
STATUS_PASS = "PASS"
STATUS_HOLD_RUNTIME = "HOLD_MEDIA_RUNTIME"
STATUS_HOLD_INPUT = "HOLD_COARSE_INDEX_INPUT"
STATUS_HOLD_EXTRACTION = "HOLD_COARSE_INDEX_EXTRACTION"
STATUS_HOLD_OUTPUT = "HOLD_OUTPUT_EXISTS"
PTS_PATTERN = re.compile(
    r"\bpts_time:(?P<value>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
)


class CoarseIndexError(RuntimeError):
    pass


def _load_json(path: Path) -> Mapping[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CoarseIndexError(f"Cannot read JSON {path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise CoarseIndexError(f"JSON root must be an object: {path}")
    return payload


def _milliseconds(seconds: str) -> int:
    try:
        return int(
            (Decimal(seconds) * Decimal(1000)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
    except InvalidOperation as exc:
        raise CoarseIndexError(f"Invalid ffmpeg PTS value: {seconds}") from exc


def parse_showinfo_pts(stderr: bytes) -> list[int]:
    values: list[int] = []
    for line in stderr.decode("utf-8", errors="replace").splitlines():
        if "showinfo" not in line or "pts_time:" not in line or " n:" not in line:
            continue
        match = PTS_PATTERN.search(line)
        if match:
            values.append(_milliseconds(match.group("value")))
    return values


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_stat_matches(source: Path, record: Mapping[str, Any]) -> bool:
    current = source.stat()
    return (
        current.st_size == record.get("size_bytes")
        and current.st_mtime_ns == record.get("mtime_ns")
    )


def _run_coarse_extraction(
    ffmpeg: Path,
    source: Path,
    staging_dir: Path,
    *,
    interval_ms: int,
    width: int,
    timeout_seconds: int,
) -> list[int]:
    interval_seconds = format(Decimal(interval_ms) / Decimal(1000), "f")
    select = f"select=isnan(prev_selected_t)+gte(t-prev_selected_t\\,{interval_seconds})"
    video_filter = f"{select},scale={width}:-2:flags=lanczos,showinfo"
    output_pattern = staging_dir / "node-%06d.jpg"
    command = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "info",
        "-nostdin",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-dn",
        "-vf",
        video_filter,
        "-fps_mode",
        "vfr",
        "-q:v",
        "3",
        "-n",
        str(output_pattern),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            shell=False,
            check=False,
            timeout=timeout_seconds,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise CoarseIndexError("Coarse index extraction timed out") from exc
    except OSError as exc:
        raise CoarseIndexError(f"ffmpeg could not be started: {exc}") from exc
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()[-2000:]
        raise CoarseIndexError(
            f"ffmpeg coarse extraction failed ({completed.returncode}): {detail}"
        )
    return parse_showinfo_pts(completed.stderr)


def _write_jsonl_atomic(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    temporary_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as handle:
            temporary_name = handle.name
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True))
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)


def build_index(
    source_manifest_path: str | os.PathLike[str],
    output_dir: str | os.PathLike[str],
    *,
    project_root: Optional[str | os.PathLike[str]] = None,
    track_map_path: Optional[str | os.PathLike[str]] = None,
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
    interval_ms: int = 1000,
    width: int = 960,
    timeout_seconds: int = 7200,
) -> dict[str, Any]:
    if timeout_seconds < 1:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": "timeout_seconds must be positive"}
    if not 500 <= interval_ms <= 2000:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": "interval_ms must be between 500 and 2000"}
    if width < 160 or width > 3840:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": "width must be between 160 and 3840"}

    root = (
        Path(project_root).expanduser().absolute()
        if project_root is not None
        else capability_gate.default_project_root()
    )
    runtime = capability_gate.discover_runtime(
        project_root=root, ffmpeg_path=ffmpeg_path, ffprobe_path=ffprobe_path
    )
    if runtime["status"] != STATUS_PASS:
        return {
            "schema_version": SCHEMA_RESULT,
            "status": STATUS_HOLD_RUNTIME,
            "output_written": False,
            "required_tools_not_ready": runtime["required_tools_not_ready"],
        }

    manifest_path = Path(source_manifest_path).expanduser().absolute()
    try:
        manifest = _load_json(manifest_path)
        if manifest.get("schema_version") != "valorant-vod-source-manifest.v1":
            raise CoarseIndexError("Unsupported source-manifest schema")
        if manifest.get("metadata_probe_status") != STATUS_PASS:
            raise CoarseIndexError("Source manifest has no accepted metadata probe")
        source_record = manifest.get("source")
        if not isinstance(source_record, Mapping):
            raise CoarseIndexError("Source manifest has no source object")
        source = Path(str(source_record.get("absolute_path"))).resolve(strict=True)
        if not _source_stat_matches(source, source_record):
            raise CoarseIndexError("Source identity no longer matches the manifest")
        start_ms = manifest.get("container", {}).get("start_ms")
        duration_ms = manifest.get("container", {}).get("duration_ms")
        if not isinstance(start_ms, int) or not isinstance(duration_ms, int) or duration_ms <= 0:
            raise CoarseIndexError("Known integer start_ms and duration_ms are required")
        source_id = source_record.get("source_id")
        if not isinstance(source_id, str) or not source_id:
            raise CoarseIndexError("Source manifest has no source_id")
        track_map = _load_json(Path(track_map_path) if track_map_path is not None else manifest_path.parent / "track-map.json")
        video_stream_index = media_provenance.first_video_stream(track_map)
    except (OSError, CoarseIndexError, media_provenance.ProvenanceError) as exc:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": str(exc)}

    output = Path(output_dir).expanduser().absolute()
    if not capability_gate.is_within_run_root(output, root):
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": "output must remain under project work/vod-runs"}
    frames_dir = output / "coarse-frames"
    index_path = output / "coarse-index.jsonl"
    if frames_dir.exists() or index_path.exists():
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_OUTPUT, "output_written": False, "detail": "coarse output already exists; use a new run directory"}
    try:
        output.mkdir(parents=True, exist_ok=True)
        if not capability_gate.is_within_run_root(output, root):
            return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": "resolved output escaped project work/vod-runs"}
        staging = Path(tempfile.mkdtemp(prefix=".coarse-", dir=output))
    except OSError as exc:
        return {"schema_version": SCHEMA_RESULT, "status": STATUS_HOLD_INPUT, "output_written": False, "detail": f"cannot prepare output directory: {exc}"}
    published_frames = False
    try:
        before = source.stat()
        producer_identity = media_provenance.build_identity(
            producer="coarse", script_path=Path(__file__),
            helper_paths=[Path(capability_gate.__file__), Path(media_provenance.__file__)],
            manifest=manifest, track_map=track_map, runtime=runtime,
            extraction_config={"source_start_ms": start_ms, "video_stream_index": video_stream_index,
                               "video_stream_selector": "0:v:0", "interval_ms": interval_ms,
                               "width": width, "image_format": "jpeg", "jpeg_quality": 3,
                               "sampling_method": "ELAPSED_INTERVAL_FROM_PREVIOUS_SELECTED_FRAME"})
        pts_values = _run_coarse_extraction(
            Path(runtime["tools"]["ffmpeg"]["selected_path"]),
            source,
            staging,
            interval_ms=interval_ms,
            width=width,
            timeout_seconds=timeout_seconds,
        )
        files = sorted(staging.glob("node-*.jpg"))
        if not files or len(files) != len(pts_values):
            raise CoarseIndexError(
                f"Frame/PTS mismatch: files={len(files)}, pts={len(pts_values)}"
            )
        if any(current <= previous for previous, current in zip(pts_values, pts_values[1:])):
            raise CoarseIndexError("Observed frame PTS are not strictly increasing")
        after = source.stat()
        if (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ino != after.st_ino
        ):
            raise CoarseIndexError("Source identity changed during extraction")

        rows: list[dict[str, Any]] = []
        for ordinal, (frame_path, actual_pts_ms) in enumerate(zip(files, pts_values)):
            actual_source_ms = actual_pts_ms - start_ms
            if actual_source_ms < 0 or actual_source_ms > duration_ms + interval_ms:
                raise CoarseIndexError(
                    f"Observed PTS falls outside the source timeline: {actual_pts_ms}"
                )
            rows.append(
                {
                    "schema_version": SCHEMA_ROW,
                    "source_id": source_id,
                    "source_start_ms": start_ms,
                    "video_stream_index": video_stream_index,
                    "source_fingerprint": producer_identity["source_fingerprint"],
                    "producer_identity": producer_identity,
                    "ordinal": ordinal,
                    "locator": {
                        "requested_ms": ordinal * interval_ms,
                        "actual_pts_ms": actual_pts_ms,
                        "actual_source_ms": actual_source_ms,
                        "status": "OBSERVED_FROM_FFMPEG_SHOWINFO",
                    },
                    "asset": {
                        "path": f"coarse-frames/{frame_path.name}",
                        "sha256": _sha256(frame_path),
                        "format": "jpeg",
                        "width_limit": width,
                        "transform": "native-frame-selected_then_resized",
                    },
                    "evidence_scope": "LOCATOR_ONLY",
                    "claim_policy": (
                        "Do not infer sub-second mechanics, motion state, shot "
                        "timing, or repeated patterns from this index node."
                    ),
                }
            )
        media_provenance.assert_unchanged(producer_identity, Path(__file__).parent)
        os.replace(staging, frames_dir)
        published_frames = True
        _write_jsonl_atomic(index_path, rows)
        return {
            "schema_version": SCHEMA_RESULT,
            "status": STATUS_PASS,
            "output_written": True,
            "source_id": source_id,
            "row_count": len(rows),
            "index_path": str(index_path),
            "frames_dir": str(frames_dir),
            "evidence_scope": "LOCATOR_ONLY",
        }
    except (OSError, CoarseIndexError, media_provenance.ProvenanceError) as exc:
        if published_frames and frames_dir.exists():
            shutil.rmtree(frames_dir)
        return {
            "schema_version": SCHEMA_RESULT,
            "status": STATUS_HOLD_EXTRACTION,
            "output_written": False,
            "detail": str(exc),
        }
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build a locator-only VOD index.")
    parser.add_argument("--source-manifest", required=True)
    parser.add_argument("--track-map", help="Defaults to track-map.json beside the source manifest")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-root")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--interval-ms", type=int, default=1000)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--timeout-seconds", type=int, default=7200)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    result = build_index(
        args.source_manifest,
        args.output_dir,
        project_root=args.project_root,
        track_map_path=args.track_map,
        ffmpeg_path=args.ffmpeg,
        ffprobe_path=args.ffprobe,
        interval_ms=args.interval_ms,
        width=args.width,
        timeout_seconds=args.timeout_seconds,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == STATUS_PASS else 3


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
