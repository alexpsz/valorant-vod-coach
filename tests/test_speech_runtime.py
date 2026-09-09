"""Opt-in actual CPU smoke; normal suite never reads recordings or loads models.

Set VALORANT_RUN_COMMUNITY_SMOKE=1 only for the specifically authorized existing
20-second WAV. This is runtime verification, never a heldout identity evaluation.
"""
import copy
import json
import os
from pathlib import Path
import socket
import time
import unittest
from unittest.mock import patch
import uuid
import wave

from valorant_prep.speech.adapters import model_identity

ROOT = Path(__file__).resolve().parents[1]


class ModelIdentityTests(unittest.TestCase):
    def test_downloader_metadata_and_documentation_do_not_change_acoustic_identity(self):
        base = ROOT / "work" / "vod-runs" / ("test-model-identity-"+uuid.uuid4().hex)
        (base / ".cache" / "huggingface").mkdir(parents=True)
        (base / "embedding").mkdir()
        (base / "config.yaml").write_text("pipeline: local\n")
        (base / "embedding" / "pytorch_model.bin").write_bytes(b"synthetic model fixture")
        with patch("importlib.metadata.version", return_value="test-version"):
            initial = model_identity(base, "test-package")
            (base / ".cache" / "huggingface" / "download.json").write_text('{"new": true}')
            (base / "README.md").write_text("changed model card")
            (base / "LICENSE.txt").write_text("test license fixture")
            (base / "diarization.gif").write_bytes(b"image")
            same = model_identity(base, "test-package")
            self.assertEqual(initial["file_identity_sha256"], same["file_identity_sha256"])
            self.assertEqual(len(initial["inference_files"]), 2)
            (base / "config.yaml").write_text("pipeline: changed\n")
            self.assertNotEqual(initial["file_identity_sha256"], model_identity(base, "test-package")["file_identity_sha256"])


@unittest.skipUnless(os.environ.get("VALORANT_RUN_COMMUNITY_SMOKE") == "1", "Real model smoke requires explicit opt-in")
class CommunityRuntimeTests(unittest.TestCase):
    def test_actual_local_community1_and_same_backend_embeddings(self):
        from valorant_prep.speech import anchor_reference, build_speaker_map, combine_segments, recommend_segments
        from valorant_prep.speech.adapters import diarize, embed_segments, offline_environment
        from valorant_prep.speech.clock import build_clock
        from valorant_prep.speech.media import fingerprint
        smoke = ROOT / "work" / "vod-runs" / "prep-implementation-20260905" / "asr-smoke"
        out = smoke / "community-smoke" / ("attempt-"+uuid.uuid4().hex)
        out.mkdir(parents=True)
        audio = smoke / "local-20s.wav"
        asr = json.loads((smoke / "result.json").read_text(encoding="utf-8"))["segments"]
        before = fingerprint(audio)
        with wave.open(str(audio), "rb") as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getsampwidth()), (1, 16000, 2))
            samples = wav.getnframes()
        offline_environment(out / "cache")
        denied = []
        def deny(*args, **kwargs):
            denied.append(str(args[1:] if args and isinstance(args[0], socket.socket) else args))
            raise RuntimeError("NETWORK_DENIED_FOR_OFFLINE_SMOKE")
        report = {"schema": "community-runtime-smoke.v1", "model_commit": "3533c8cf8e369892e6b79ff1bf80f7b0286a54ee",
                  "audio_path": str(audio), "audio_fingerprint": before, "device": "cpu",
                  "audio_duration_s": samples/16000, "clock_acceptance": "UNVERIFIED_SMOKE_ONLY",
                  "requested_parent_source_window_ms": [150000, 170000],
                  "accuracy_acceptance": "NOT_HUMAN_OR_HELDOUT_VALIDATED", "network_attempts": denied,
                  "test_annotation_provenance": "SYNTHETIC_TEST_LABELS_NOT_ACTUAL_PLAYER_IDENTITIES"}
        total_start = time.perf_counter()
        try:
            with patch("socket.socket.connect", deny), patch("socket.socket.connect_ex", deny), patch("socket.create_connection", deny):
                start = time.perf_counter()
                turns, exclusive, identity, pipeline = diarize(audio, {"diarization_model_path": str(ROOT / ".tools" / "models" / "community-1"), "device": "cpu"})
                report["diarization_elapsed_s"] = round(time.perf_counter()-start, 3)
                report.update(model_identity=identity, regular_turns=turns, exclusive_turns=exclusive)
                clock = build_clock([{"pts_ms": 150000, "samples": samples}], 16000)
                source = {"source_id": "authorized-20s-smoke-only", "fingerprint": before}
                segments = combine_segments(asr, turns, clock, "community-smoke", source, 0, "SMOKE_CLOCK_UNVERIFIED", identity["file_identity_sha256"])
                start = time.perf_counter()
                embed_segments(audio, segments, pipeline, identity)
                report["embedding_elapsed_s"] = round(time.perf_counter()-start, 3)
                usable = [s for s in segments if s.get("embedding")]
                report.update(detected_clusters=len({t["speaker"] for t in turns}), regular_turn_count=len(turns),
                              combined_segment_count=len(segments), overlap_segment_count=sum(s["overlap"] for s in segments),
                              embedding_count=len(usable), embedding_dimensions=sorted({len(s["embedding"]) for s in usable}),
                              recommended_reference_count=len(recommend_segments(segments)))
                self.assertGreater(len(turns), 0)
                self.assertGreater(len(usable), 0, "No structurally eligible 2-8s reference in this smoke window")
                self.assertEqual(len({s["embedding_model"] for s in usable}), 1)
                # Exercise a test anchor without assigning any real participant.
                first = usable[0]
                annotation = {"annotation_id": "SMOKE_SYNTHETIC_ANCHOR", "action": "CONFIRM_SINGLE_SPEAKER",
                              "segment_id": first["segment_id"], "participant_id": "TEST_ONLY_NOT_A_PLAYER",
                              "scope": "THIS_MATCH_SIMILAR_SPEECH", "sample_use": "CLEAN_REFERENCE",
                              "anchor_reference": anchor_reference(first)}
                mapping = build_speaker_map(segments, [annotation], [{"participant_id": "TEST_ONLY_NOT_A_PLAYER"}], 1)
                report["test_mapping_counts"] = mapping["counts"]
                self.assertEqual(mapping["counts"]["human_reference_annotations"], 1)
                self.assertFalse(mapping["policy"]["named_inference_allowed"])
                (out / "segments-private.json").write_text(json.dumps(segments, ensure_ascii=False, indent=2), encoding="utf-8")
                (out / "test-mapping-private.json").write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
                del pipeline
            self.assertEqual(denied, [], "A runtime network connection was attempted and blocked")
            self.assertEqual(fingerprint(audio), before)
            report["status"] = "COMMUNITY1_RUNTIME_PASS"
        except BaseException as exc:
            report.update(status="COMMUNITY1_RUNTIME_FAILED", error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            report["total_elapsed_s"] = round(time.perf_counter()-total_start, 3)
            (out / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps({k: v for k, v in report.items() if k not in {"regular_turns", "exclusive_turns", "model_identity"}}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    unittest.main()
