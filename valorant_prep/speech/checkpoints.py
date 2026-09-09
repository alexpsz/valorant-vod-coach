"""Atomic, content-checked stage reuse scoped to one draft's ignored work tree."""
from __future__ import annotations

import hashlib
import importlib.metadata
import inspect
import json
from pathlib import Path

from ..contracts import atomic_json
from .media import digest_file


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def package_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def decode_key(source, stream, cap):
    return digest(["decode-checkpoint.v1", source["path"], source["fingerprint"], stream,
                   {k: cap[k] for k in ("ffmpeg", "ffprobe")},
                   [digest_file(Path(__file__).with_name(n)) for n in ("media.py", "clock.py")]])


def asr_key(decoded_key, model, config):
    from .adapters import transcribe
    return digest(["asr-checkpoint.v1", decoded_key, model, inspect.getsource(transcribe),
                   {k: package_version(k) for k in ("ctranslate2", "av", "numpy")},
                   {"device": config.get("device", "cpu"), "compute_type": config.get("compute_type", "int8"),
                    "language": config.get("language"), "core": config.get("asr_core_s", 60),
                    "context": config.get("asr_context_s", 2)}])


class Checkpoints:
    def __init__(self, directory, work_root):
        self.directory = Path(directory).resolve()
        self.work_root = Path(work_root).resolve()
        if not self.directory.is_relative_to(self.work_root):
            raise ValueError("CHECKPOINT_OUTSIDE_WORK")
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, stage, key, payload, artifacts=()):
        records = []
        for artifact in artifacts:
            path = Path(artifact).resolve(strict=True)
            if not path.is_relative_to(self.work_root):
                raise ValueError("CHECKPOINT_ARTIFACT_OUTSIDE_WORK")
            records.append({"path": str(path), "sha256": digest_file(path)})
        value = {"schema": "speech-stage-checkpoint.v1", "stage": stage, "key": key,
                 "payload": payload, "payload_sha256": digest(payload), "artifacts": records}
        atomic_json(self.directory / f"{stage}-{key}.json", value)

    def load(self, stage, key):
        try:
            value = json.loads((self.directory / f"{stage}-{key}.json").read_text(encoding="utf-8"))
            if value["schema"] != "speech-stage-checkpoint.v1" or value["stage"] != stage or value["key"] != key:
                return None
            if digest(value["payload"]) != value["payload_sha256"]:
                return None
            for item in value["artifacts"]:
                path = Path(item["path"]).resolve(strict=True)
                if not path.is_relative_to(self.work_root) or digest_file(path) != item["sha256"]:
                    return None
            return value["payload"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
