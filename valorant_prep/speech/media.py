"""Read-only explicit-stream PCM derivation; no codec dependencies in Python."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import wave

from .clock import build_clock


def run(args, log_path=None):
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
              "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    if log_path:
        with Path(log_path).open("xb") as log:
            p = subprocess.run([str(x) for x in args], stderr=log, **kwargs)
        if p.returncode:
            raise RuntimeError(f"COMMAND_FAILED_{p.returncode}: see {log_path}")
    else:
        p = subprocess.run([str(x) for x in args], stderr=subprocess.PIPE, **kwargs)
        if p.returncode:
            raise RuntimeError(f"COMMAND_FAILED_{p.returncode}: {p.stderr.decode(errors='replace')[-1500:]}")
    return p.stdout.decode(errors="replace")


def tool_path(name, project_root, config):
    explicit = config.get(name)
    candidates = [explicit] if explicit else []
    suffix = ".exe" if os.name == "nt" else ""
    candidates += [Path(project_root) / ".tools" / "ffmpeg" / "bin" / (name + suffix)]
    if os.environ.get("FFMPEG_HOME"):
        candidates += [Path(os.environ["FFMPEG_HOME"]) / "bin" / (name + suffix)]
    candidates += [shutil.which(name)]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return None


def fingerprint(path):
    stat = Path(path).stat()
    return {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def digest_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as f:
        for data in iter(lambda: f.read(1024*1024), b""):
            digest.update(data)
    return digest.hexdigest()


def inspect_source(path, ffprobe):
    before = fingerprint(path)
    result = json.loads(run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    if before != fingerprint(path):
        raise ValueError("SOURCE_CHANGED_DURING_PROBE")
    return result


FRAME = re.compile(r"\bn:(\d+)\s+pts:(-?\d+)\s+pts_time:([^ ]+).*?\brate:(\d+)\s+nb_samples:(\d+)")


def decode_audio(source, stream_index, output, ffmpeg, ffprobe):
    output = Path(output)
    source_path = Path(source["path"]).resolve(strict=True)
    before = fingerprint(source_path)
    if before != source["fingerprint"]:
        raise ValueError("SOURCE_FINGERPRINT_CHANGED")
    probe = inspect_source(source_path, ffprobe)
    streams = probe.get("streams", [])
    chosen = [s for s in streams if s["index"] == stream_index and s["codec_type"] == "audio"]
    if len(chosen) != 1:
        raise ValueError("SELECTED_GLOBAL_STREAM_IS_NOT_AUDIO")
    stream = chosen[0]
    rate, channels = int(stream["sample_rate"]), int(stream["channels"])
    raw, log = output / "decoded.s16le", output / "decode.log"
    command = [ffmpeg, "-nostdin", "-n", "-hide_banner", "-loglevel", "info", "-copyts",
               "-i", source_path, "-map", f"0:{stream_index}", "-vn", "-sn", "-dn",
               "-af", f"aformat=sample_fmts=s16,asettb=expr=1/{rate},ashowinfo", "-c:a", "pcm_s16le", "-f", "s16le", raw]
    try:
        run(command, log)
        frames = []
        with log.open(encoding="utf-8", errors="replace") as f:
            for line in f:
                match = FRAME.search(line)
                if match:
                    _, pts_samples, _, observed_rate, count = match.groups()
                    if int(observed_rate) != rate:
                        raise ValueError("DECODE_SAMPLE_RATE_CHANGED")
                    # pts_time is a human-readable rounded string; at hour-scale
                    # timestamps it loses milliseconds. Integer PTS uses our
                    # explicit 1/sample_rate filter timebase instead.
                    frames.append({"pts_ms": int(pts_samples)*1000/rate, "samples": int(count)})
        if sum(f["samples"] for f in frames) * channels * 2 != raw.stat().st_size:
            raise ValueError("DECODE_FRAME_SAMPLE_COUNT_MISMATCH")
        origin_pts = float(probe.get("format", {}).get("start_time", 0))*1000
        clock = build_clock(frames, rate, origin_pts)
        original = output / "original-channels.wav"
        with raw.open("rb") as inp, wave.open(str(original), "wb") as wav:
            wav.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
            for op in clock["operations"]:
                remaining = op["fill_samples"] * channels * 2
                while remaining:
                    count = min(remaining, 1024*1024)
                    wav.writeframesraw(bytes(count))
                    remaining -= count
                wav.writeframesraw(inp.read(op["decoded_samples"] * channels * 2))
        mono = output / "model-mono16k.wav"
        resample = [ffmpeg, "-nostdin", "-n", "-v", "error", "-i", original,
                    "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", mono]
        run(resample, output / "resample.log")
        with wave.open(str(mono), "rb") as wav:
            mono_samples = wav.getnframes()
        if abs(mono_samples/16000-clock["sample_count"]/rate) > 1/16000:
            raise ValueError("RESAMPLE_DURATION_MISMATCH")
        clock["model_sample_rate"] = 16000
        clock["model_sample_count"] = mono_samples
        # Raw bytes are retained as a decode audit artifact; never touch source.
        clock.pop("operations")
        (output / "clock.json").write_text(json.dumps(clock, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"source_id": source["source_id"], "source_fingerprint": before,
                "stream_index": stream_index, "all_streams": streams, "selected_stream": stream,
                "clock": clock, "original_channels_path": str(original), "model_audio_path": str(mono),
                "commands": [[str(x) for x in command], [str(x) for x in resample]],
                "artifacts": [{"path": str(p), "sha256": digest_file(p)} for p in (original, mono, output / "clock.json")],
                "decoder_trim": "Decoder-applied skip_samples and discard_padding; clock uses post-trim ashowinfo frames",
                "source_media_upload": False}
    finally:
        if before != fingerprint(source_path):
            raise ValueError("SOURCE_CHANGED_DURING_DECODE")


def read_mono(path, start_s=0, end_s=None):
    import numpy as np
    with wave.open(str(path), "rb") as wav:
        if wav.getnchannels() != 1 or wav.getsampwidth() != 2 or wav.getframerate() != 16000:
            raise ValueError("MODEL_INPUT_MUST_BE_MONO16K_PCM16")
        start = round(start_s*16000)
        end = min(wav.getnframes(), round(end_s*16000)) if end_s is not None else wav.getnframes()
        wav.setpos(start)
        return np.frombuffer(wav.readframes(end-start), dtype="<i2").astype(np.float32) / 32768


def write_clip(path, target, start_s, end_s):
    with wave.open(str(path), "rb") as src, wave.open(str(target), "wb") as dst:
        dst.setparams(src.getparams())
        first = max(0, round(start_s*src.getframerate()))
        last = min(src.getnframes(), round(end_s*src.getframerate()))
        src.setpos(first)
        dst.writeframes(src.readframes(last-first))
