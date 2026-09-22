"""Generation identity for local media ledgers; hashes derivatives/code, stats VODs.

This stamps the implementation that actually generated new evidence. It must
never be used to backfill an identity onto historical, unstamped evidence.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "valorant-media-producer-identity.v1"
SCRIPT_PREFIX = ".agents/skills/valorant-vod-coach/scripts/"


class ProvenanceError(ValueError):
    pass


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def file_fingerprint(path: Path) -> dict[str, int]:
    stat = path.stat()
    return {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _source_fingerprint(record: Mapping[str, Any]) -> dict[str, Any]:
    source = Path(record["absolute_path"]).resolve(strict=True)
    stat = source.stat()
    actual = {"absolute_path": str(source), "size_bytes": stat.st_size,
              "mtime_ns": stat.st_mtime_ns, "filesystem_device": stat.st_dev,
              "filesystem_inode": stat.st_ino}
    if not source.is_file() or any(record.get(key) != actual[key] for key in ("size_bytes", "mtime_ns")):
        raise ProvenanceError("Source identity changed before provenance capture")
    for key in ("filesystem_device", "filesystem_inode"):
        if record.get(key) is not None and record[key] != actual[key]:
            raise ProvenanceError("Source filesystem identity differs from manifest")
    return actual


def first_video_stream(track_map: Mapping[str, Any]) -> int:
    if track_map.get("status") != "PASS" or track_map.get("selected_backend") != "ffprobe":
        raise ProvenanceError("Generation identity requires accepted ffprobe track enumeration")
    tracks = track_map.get("tracks", [])
    videos = [t for t in tracks if isinstance(t, dict) and t.get("type") == "video"]
    if not videos:
        raise ProvenanceError("Track map has no video stream")
    indices = []
    for track in videos:
        index = track.get("backend_track_id")
        if (not isinstance(index, int) or isinstance(index, bool) or index < 0
                or track.get("track_id") != f"ffprobe:{index}"):
            raise ProvenanceError("Video stream has no trustworthy absolute ffprobe index")
        indices.append(index)
    if len(set(indices)) != len(indices) or indices != sorted(indices):
        raise ProvenanceError("Video track ordering differs from ffprobe stream ordering")
    return indices[0]


def build_identity(*, producer: str, script_path: Path, helper_paths: Sequence[Path],
                   manifest: Mapping[str, Any], runtime: Mapping[str, Any],
                   extraction_config: Mapping[str, Any], track_map: Mapping[str, Any] | None = None,
                   request: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if producer not in ("coarse", "native", "dense"):
        raise ProvenanceError("Unknown media producer")
    record = manifest["source"]
    if track_map is not None and track_map.get("source_id") != record.get("source_id"):
        raise ProvenanceError("Track map source differs from manifest")
    tools = {}
    for name in ("ffmpeg", "ffprobe"):
        tool = runtime.get("tools", {}).get(name, {})
        path, version = tool.get("selected_path"), tool.get("version_line")
        if not isinstance(path, str) or not isinstance(version, str) or not version.strip():
            raise ProvenanceError(f"Missing {name} executable/version generation identity")
        selected = Path(path).resolve(strict=True)
        if not selected.is_file():
            raise ProvenanceError(f"Selected {name} is not a file")
        tools[name] = {"selected_path": str(selected), "version_line": version,
                       "file_fingerprint": file_fingerprint(selected)}
    def code_file(path: Path) -> dict[str, str]:
        return {"path": SCRIPT_PREFIX + path.name, "sha256": file_sha256(path)}
    identity = {"schema_version": SCHEMA_VERSION, "producer": producer,
                "script": code_file(script_path),
                "helpers": [code_file(path) for path in sorted(helper_paths, key=lambda p: p.name)],
                "source_manifest_sha256": canonical_sha256(manifest),
                "source_fingerprint": _source_fingerprint(record), "tools": tools,
                "extraction_config": dict(extraction_config)}
    if track_map is not None:
        identity["track_map_sha256"] = canonical_sha256(track_map)
    if request is not None:
        identity["request_sha256"] = canonical_sha256(request)
    identity["fingerprint_sha256"] = canonical_sha256(identity)
    return identity


def assert_unchanged(identity: Mapping[str, Any], script_directory: Path) -> None:
    """Catch source, code or executable replacement during generation."""
    recorded_source = identity["source_fingerprint"]
    if _source_fingerprint(recorded_source) != recorded_source:
        raise ProvenanceError("Source changed during evidence generation")
    for record in (identity["script"], *identity["helpers"]):
        path = script_directory / Path(record["path"]).name
        if file_sha256(path) != record["sha256"]:
            raise ProvenanceError("Media implementation changed during generation")
    for tool in identity["tools"].values():
        if file_fingerprint(Path(tool["selected_path"])) != tool["file_fingerprint"]:
            raise ProvenanceError("Media executable changed during generation")
