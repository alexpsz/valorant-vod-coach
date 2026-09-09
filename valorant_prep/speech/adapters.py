"""Actual optional local model adapters. Import only inside the offline worker."""
from __future__ import annotations

import gc
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path

from .clock import chunk_windows, owns_word
from .media import read_mono

_dll_directories = []


def configure_acceleration(config):
    """Make the isolated Torch CUDA DLLs available to CTranslate2 on Windows."""
    if not any(config.get(key, config.get("device", "cpu")) == "cuda"
               for key in ("asr_device", "diarization_device")):
        return
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA_REQUESTED_BUT_UNAVAILABLE")
    if os.name == "nt":
        directory = str(Path(torch.__file__).parent / "lib")
        if directory not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
            _dll_directories.append(os.add_dll_directory(directory))


def offline_environment(cache_dir):
    # The serial speech worker owns these process settings, never an existing NeMo process.
    settings = {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                "HF_HUB_DISABLE_TELEMETRY": "1", "PYANNOTE_METRICS_ENABLED": "0",
                "DO_NOT_TRACK": "1", "HF_HOME": str(cache_dir), "TORCH_HOME": str(cache_dir),
                "XDG_CACHE_HOME": str(cache_dir), "MPLCONFIGDIR": str(Path(cache_dir)/"matplotlib")}
    os.environ.update(settings)


def model_identity(path, package):
    base = Path(path).resolve(strict=True)
    inference_suffixes = {".bin", ".safetensors", ".pt", ".pth", ".ckpt", ".onnx", ".npz",
                          ".json", ".yaml", ".yml", ".txt", ".model", ".tiktoken"}
    def is_inference_file(p):
        relative = p.relative_to(base)
        if any(part.startswith(".") for part in relative.parts):
            return False
        if any(part.lower() in {"docs", "doc", "examples", "assets"} for part in relative.parts[:-1]):
            return False
        if p.stem.lower() in {"readme", "license", "licence", "notice", "changelog", "authors", "citation"}:
            return False
        return p.is_file() and p.suffix.lower() in inference_suffixes
    files = sorted(p for p in base.rglob("*") if is_inference_file(p)) if base.is_dir() else [base]
    if not files:
        raise ValueError("MODEL_DIRECTORY_EMPTY")
    entries = []
    for p in files:
        s = p.stat()
        if s.st_size == 0:
            raise ValueError(f"MODEL_FILE_EMPTY: {p.name}")
        # Hash small inference configs/tokenizers; large weights retain the
        # project's lightweight size/mtime identity. Downloader bookkeeping and
        # model-card edits are deliberately not acoustic dependencies.
        small_sha = hashlib.sha256(p.read_bytes()).hexdigest() if s.st_size <= 1024*1024 else None
        entries.append([str(p.relative_to(base)) if base.is_dir() else p.name, s.st_size, s.st_mtime_ns, small_sha])
    return {"path": str(base), "package": package, "package_version": importlib.metadata.version(package),
            "file_identity_sha256": hashlib.sha256(json.dumps(entries).encode()).hexdigest(),
            "inference_files": [entry[0] for entry in entries],
            "identity_method": "inference-files.v2: paths/sizes/mtimes + small-file SHA256; no whole-weight hash"}


def transcribe(path, duration_s, config, progress=None):
    from faster_whisper import WhisperModel
    identity = model_identity(config["asr_model_path"], "faster-whisper")
    model = WhisperModel(str(Path(config["asr_model_path"]).resolve()),
                         device=config.get("device", "cpu"), compute_type=config.get("compute_type", "int8"),
                         local_files_only=True)
    chunks = chunk_windows(duration_s, float(config.get("asr_core_s", 60)), float(config.get("asr_context_s", 2)))
    rows = []
    try:
        for ci, chunk in enumerate(chunks):
            if progress:
                progress({"stage": "asr", "chunk": ci+1, "chunks": len(chunks)})
            read_start, read_end = chunk["read"]
            # Original timeline is never compacted. Context is read afresh and
            # words are assigned to exactly one core by their absolute midpoint.
            audio = read_mono(path, read_start, read_end)
            segments, info = model.transcribe(audio, task="transcribe", language=config.get("language"),
                                               word_timestamps=True, vad_filter=False,
                                               condition_on_previous_text=False, beam_size=5)
            for seg in segments:
                words = []
                for word in seg.words or []:
                    start, end = read_start+word.start, read_start+word.end
                    if end > start and owns_word(chunk, start, end, ci == len(chunks)-1):
                        words.append({"start": start, "end": end, "word": word.word})
                if words:
                    rows.append({"start": words[0]["start"], "end": words[-1]["end"],
                                 "text": "".join(w["word"] for w in words), "words": words,
                                 "language": info.language, "text_status": "ASR_UNVERIFIED"})
                elif not seg.words:
                    start, end = read_start+seg.start, read_start+seg.end
                    if end > start and owns_word(chunk, start, end, ci == len(chunks)-1):
                        rows.append({"start": start, "end": end, "text": seg.text, "words": [],
                                     "language": info.language, "text_status": "ASR_UNVERIFIED_NO_WORD_ALIGNMENT"})
        return rows, identity
    finally:
        del model
        gc.collect()


def diarize(path, config, progress=None):
    import torch
    import yaml
    from pyannote.audio import Pipeline
    identity = model_identity(config["diarization_model_path"], "pyannote.audio")
    pipeline_dir = Path(config["diarization_model_path"]).resolve()
    pipeline_config = yaml.safe_load((pipeline_dir / "config.yaml").read_text(encoding="utf-8"))
    if pipeline_config.get("pipeline", {}).get("name") != "pyannote.audio.pipelines.SpeakerDiarization":
        raise ValueError("ONLY_LOCAL_COMMUNITY1_SPEAKER_DIARIZATION_PIPELINE_ALLOWED")
    pipeline = Pipeline.from_pretrained(str(Path(config["diarization_model_path"]).resolve()))
    pipeline.to(torch.device(config.get("device", "cpu")))
    if config.get("device") == "cuda":
        pipeline.segmentation_batch_size = int(config.get("segmentation_batch_size", 8))
        pipeline.embedding_batch_size = int(config.get("embedding_batch_size", 8))
    # Full source-local waveform, single global clustering call, no imposed five-speaker count.
    waveform = torch.from_numpy(read_mono(path)).unsqueeze(0)
    import time
    last_event = [0.0, None]
    def hook(step, artifact=None, *, total=None, completed=None, **kwargs):
        instant = time.monotonic()
        if progress and (step != last_event[1] or instant-last_event[0] >= 2 or completed == total):
            value = {"stage": "diarization", "substage": step, "device": config.get("device", "cpu")}
            if total is not None and completed is not None:
                value.update(chunk=int(completed), chunks=int(total))
            progress(value)
            last_event[:] = [instant, step]
    result = pipeline({"waveform": waveform, "sample_rate": 16000}, hook=hook)
    turns = [{"start": turn.start, "end": turn.end, "speaker": speaker}
             for turn, _, speaker in result.speaker_diarization.itertracks(yield_label=True)]
    exclusive = [{"start": turn.start, "end": turn.end, "speaker": speaker}
                 for turn, _, speaker in result.exclusive_speaker_diarization.itertracks(yield_label=True)]
    return turns, exclusive, identity, pipeline


def embed_segments(path, segments, pipeline, identity):
    import torch
    # Same instantiated backend that produced this run's global diarization.
    # This private API is pinned to pyannote.audio 4.0.4 and fails explicitly if changed.
    backend = getattr(pipeline, "_embedding", None)
    if backend is None or backend.sample_rate != 16000:
        raise RuntimeError("COMMUNITY1_EMBEDDING_API_UNAVAILABLE_OR_WRONG_RATE")
    model_id = "community-1/embedding:" + identity["file_identity_sha256"] + ":" + identity["package_version"]
    for segment in segments:
        if not segment["quality"]["reference_eligible"]:
            continue
        start, end = segment["model_window_s"]
        data = read_mono(path, start, end)
        if len(data) < backend.min_num_samples:
            continue
        with torch.inference_mode():
            vector = backend(torch.from_numpy(data)[None, None, :])[0]
        import numpy as np
        if np.isfinite(vector).all() and np.linalg.norm(vector) > 0:
            segment["embedding"] = vector.tolist()
            segment["embedding_model"] = model_id


def release_pipeline(pipeline):
    del pipeline
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass
