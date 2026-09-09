"""Handoff integrity fixtures; no video decoding or real source media is used."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from valorant_prep.contracts import PrepError, atomic_json, default_context, fingerprint
from valorant_prep.handoff import file_hash, freeze_handoff, validate_handoff
from valorant_prep.speech.timing import timing_for_segment, validate_timing_check


ROOT = Path(__file__).resolve().parents[1]


class AudioTimingHandoffTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / "work/vod-runs"
        work.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="audio-timing-handoff-test-", dir=work)
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / "project"
        self.run = self.root / "work/vod-runs/prep-test"
        self.run.mkdir(parents=True)
        skill = self.root / ".agents/skills/valorant-vod-coach/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("# Synthetic test skill\n", encoding="utf-8")
        template = self.root / "docs/design/templates/agent-analysis-handoff.prompt.md"
        template.parent.mkdir(parents=True)
        template.write_text("# Synthetic template\n---\nReview {{HANDOFF_PATH}}\n", encoding="utf-8")
        source_path = base / "synthetic-source.mkv"
        source_path.write_bytes(b"metadata-only test fixture; never decoded")
        self.source = {"source_id": "pov", "path": str(source_path), "role": "pov",
                       "fingerprint": fingerprint(source_path), "duration_ms": 5000,
                       "streams": [{"index": 0, "codec_type": "video"},
                                   {"index": 1, "codec_type": "audio", "sample_rate": "48000"}]}
        self.rows = []
        for i in range(2):
            clip = self.run / f"clip-{i}.wav"
            with wave.open(str(clip), "wb") as wav:
                wav.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(48000 * 4 * 2))
            self.rows.append({"segment_id": f"s{i}", "source_id": "pov", "stream_index": 1,
                "source_fingerprint": self.source["fingerprint"], "source_window_ms": [1250, 3250],
                "model_window_s": [1, 3], "text_source_window_ms": [1400, 3000],
                "evidence_version": "synthetic-e1", "clip_path": str(clip),
                "clip_sha256": file_hash(clip), "quality": {"missing_source": False}})
        check = validate_timing_check({"segment_id": "s0", "status": "MATCHED"}, self.rows[0], [self.source])
        check["revision"] = 2
        self.draft = {"draft_id": "prep-test", "revision": 2, "context": default_context(),
                      "processing": {"status": "READY", "gaps": []}, "sources": [self.source],
                      "segments": self.rows, "annotations": [], "timing_checks": [check],
                      "speaker_map": {"revision": 2, "assignments": [], "counts": {}}}
        self.project_timing()

    def project_timing(self):
        self.draft["audio_timing"] = {"segments": [timing_for_segment(s, self.draft["sources"],
                                                  self.draft["timing_checks"]) for s in self.rows]}

    def freeze(self):
        return freeze_handoff(self.root, self.run, self.draft)

    def validate(self, submission):
        return validate_handoff(submission["handoff_path"], self.root)

    def mutate_timing_and_reseal(self, submission, mutate):
        manifest_path = Path(submission["handoff_path"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        artifact = manifest["prepared_artifacts"]["audio-timing-review"]
        path = Path(artifact["path"])
        value = json.loads(path.read_text(encoding="utf-8"))
        mutate(value)
        atomic_json(path, value)
        artifact["sha256"] = file_hash(path)
        atomic_json(manifest_path, manifest)
        atomic_json(manifest_path.parent / "COMPLETE.json", {"submission_id": manifest["submission_id"],
                                                            "manifest_sha256": file_hash(manifest_path)})

    def test_valid_optional_and_old_absent_optional_both_pass(self):
        submission = self.freeze()
        self.assertEqual(self.validate(submission)["status"], "PASS")
        manifest_path = Path(submission["handoff_path"])
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        del manifest["prepared_artifacts"]["audio-timing-review"]
        atomic_json(manifest_path, manifest)
        atomic_json(manifest_path.parent / "COMPLETE.json", {"submission_id": manifest["submission_id"],
                                                            "manifest_sha256": file_hash(manifest_path)})
        checked = self.validate(submission)
        self.assertEqual(checked["status"], "PASS", checked)
        self.assertNotIn("audio-timing-review", checked["snapshots"])

    def test_changed_checked_clip_holds_new_freeze_even_if_size_mtime_preserved(self):
        clip = Path(self.rows[0]["clip_path"])
        stat = clip.stat()
        data = bytearray(clip.read_bytes())
        data[-1] ^= 1
        clip.write_bytes(data)
        os.utime(clip, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(fingerprint(clip), {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns})
        with self.assertRaises(PrepError) as raised:
            self.freeze()
        self.assertEqual(raised.exception.code, "HOLD_AUDIO_TIMING_EVIDENCE")
        self.assertFalse((self.run / "handoffs").exists())

    def test_changed_checked_clip_invalidates_frozen_handoff(self):
        submission = self.freeze()
        clip = Path(self.rows[0]["clip_path"])
        stat = clip.stat()
        data = bytearray(clip.read_bytes())
        data[-1] ^= 1
        clip.write_bytes(data)
        os.utime(clip, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.validate(submission)["status"], "HOLD_INVALID_HANDOFF")

    def test_unchecked_clip_is_not_hashed(self):
        unchecked = Path(self.rows[1]["clip_path"])
        def limited_hash(path):
            self.assertNotEqual(Path(path), unchecked, "Must not hash every prepared clip")
            return file_hash(path)
        with patch("valorant_prep.handoff.file_hash", side_effect=limited_hash):
            submission = self.freeze()
            self.assertEqual(self.validate(submission)["status"], "PASS")

    def test_historical_stale_check_does_not_hash_new_derivative(self):
        self.rows[0]["evidence_version"] = "synthetic-e2"
        self.project_timing()
        self.assertEqual(self.draft["audio_timing"]["segments"][0]["status"], "STALE")
        clips = {Path(row["clip_path"]) for row in self.rows}
        def limited_hash(path):
            self.assertNotIn(Path(path), clips)
            return file_hash(path)
        with patch("valorant_prep.handoff.file_hash", side_effect=limited_hash):
            submission = self.freeze()
            self.assertEqual(self.validate(submission)["status"], "PASS")

    def test_safe_runtime_downgrade_allowed_but_cannot_bypass_real_clip_hash(self):
        self.draft["audio_timing"]["segments"][0].update(status="STALE", reason="RUNTIME_DISK_CHECK", current_check=None)
        submission = self.freeze()
        self.assertEqual(self.validate(submission)["status"], "PASS")
        clip = Path(self.rows[0]["clip_path"])
        clip.write_bytes(b"replaced")
        self.draft["revision"] = self.draft["speaker_map"]["revision"] = 3
        with self.assertRaises(PrepError):
            self.freeze()

    def test_tampered_schema_revision_or_scope_rejected_despite_valid_checksums(self):
        for change in ({"schema_version": "other"}, {"revision": 99},
                       {"verification_scope": "WHOLE_SOURCE"}, {"whole_recording_verified": True}):
            with self.subTest(change=change):
                # Each revision gets a separate immutable fixture submission.
                self.draft["revision"] += 1
                self.draft["speaker_map"]["revision"] = self.draft["revision"]
                submission = self.freeze()
                self.mutate_timing_and_reseal(submission, lambda value: value.update(change))
                self.assertEqual(self.validate(submission)["status"], "HOLD_INVALID_HANDOFF")

    def test_forged_checked_status_and_source_coordinates_rejected(self):
        mutators = [lambda value: value["segments"][1].update(status="USER_CHECKED"),
                    lambda value: value["segments"][0].update(source_id="replay"),
                    lambda value: value["segments"][0].update(source_window_ms=[0, 2000]),
                    lambda value: value["segments"][0].update(whole_source_sync_verified=True),
                    lambda value: value["checks"][0].update(whole_source_sync_verified=True),
                    lambda value: value["checks"][0].update(revision=value["revision"] + 1),
                    lambda value: value["segments"].pop()]
        for mutate in mutators:
            self.draft["revision"] += 1
            self.draft["speaker_map"]["revision"] = self.draft["revision"]
            submission = self.freeze()
            self.mutate_timing_and_reseal(submission, mutate)
            self.assertEqual(self.validate(submission)["status"], "HOLD_INVALID_HANDOFF")

    def test_changed_check_binding_cannot_keep_checked_projection(self):
        submission = self.freeze()
        self.mutate_timing_and_reseal(submission,
            lambda value: value["checks"][0]["anchor_reference"].update(stream_index=9))
        self.assertEqual(self.validate(submission)["status"], "HOLD_INVALID_HANDOFF")

    def test_freeze_builds_missing_projection_without_mutating_draft_or_source(self):
        del self.draft["audio_timing"]
        before = copy.deepcopy(self.draft)
        source_before = fingerprint(Path(self.source["path"]))
        submission = self.freeze()
        self.assertEqual(self.draft, before)
        self.assertEqual(fingerprint(Path(self.source["path"])), source_before)
        checked = self.validate(submission)
        self.assertEqual(checked["status"], "PASS", checked)
        self.assertEqual(len(checked["snapshots"]["audio-timing-review"]["segments"]), 2)
        self.assertTrue(any(g["code"] == "AUDIO_TIMING_UNVERIFIED"
                            for g in checked["manifest"]["coverage_and_gaps"]["gaps"]))


if __name__ == "__main__":
    unittest.main()
