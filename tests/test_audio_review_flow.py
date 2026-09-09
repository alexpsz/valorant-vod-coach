"""Integrated review persistence, HTTP, and frozen-handoff checks using fixtures."""
from __future__ import annotations

import copy
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import threading
import unittest
import uuid
import wave

from valorant_prep.contracts import PrepError, atomic_json, fingerprint
from valorant_prep.handoff import file_hash, validate_handoff
from valorant_prep.server import LocalServer
from valorant_prep.store import PrepStore

ROOT = Path(__file__).resolve().parents[1]


class AudioReviewFlowTests(unittest.TestCase):
    def setUp(self):
        self.base = ROOT / "work/vod-runs" / ("audio-review-test-" + uuid.uuid4().hex[:10])
        self.root = self.base / "project"
        self.root.mkdir(parents=True)
        for name in ("docs/design/templates/agent-analysis-handoff.prompt.md", ".agents/skills/valorant-vod-coach/SKILL.md"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        self.source = self.base / "synthetic-source.mkv"
        self.source.write_bytes(b"Synthetic metadata fixture only; never decoded.")
        self.before = fingerprint(self.source)
        self.store = PrepStore(self.root)
        self.addCleanup(self.store.close)
        self.draft = self.store.create()
        source = {"source_id": "source-pov", "role": "pov", "path": str(self.source),
                  "duration_ms": 15000, "fingerprint": self.before,
                  "streams": [{"index": 0, "codec_type": "video"},
                              {"index": 2, "codec_type": "audio", "sample_rate": "48000"}]}
        self.draft["sources"] = [source]
        self.draft["processing"] = {"status": "READY", "stage": "complete", "gaps": []}
        clip = self.store.directory(self.draft["draft_id"]) / "fixture.wav"
        with wave.open(str(clip), "wb") as f:
            f.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
            f.writeframes(b"\0\0" * 48000 * 4)
        clip_hash = hashlib.sha256(clip.read_bytes()).hexdigest()
        self.draft["segments"] = [{"segment_id": f"seg-{i}", "source_id": source["source_id"],
            "stream_index": 2, "source_fingerprint": self.before, "source_window_ms": [i*5000, i*5000+4000],
            "model_window_s": [i*5, i*5+4], "text_source_window_ms": [i*5000+100, i*5000+3500],
            "text_raw": "synthetic test", "evidence_version": "fixture.v1", "acoustic_version": "fixture.v1",
            "clip_path": str(clip), "clip_sha256": clip_hash, "cluster_id": f"c-{i}",
            "embedding": [1., 0.], "embedding_model": "fixture-only", "overlap": False,
            "source_types": ["HUMAN_COMMUNICATION"], "quality": {"single_speaker": True,
            "reference_eligible": True, "missing_source": False}} for i in (1, 2)]
        self.store._map(self.draft)
        self.store._save(self.draft)

    def timing(self, d, status="MATCHED", **extra):
        return self.store.check_timing(d["draft_id"], {"expected_revision": d["revision"],
            "segment_id": "seg-1", "status": status, **extra})

    def test_annotation_feedback_survives_reload_without_reprocessing(self):
        d = self.store.annotate(self.draft["draft_id"], {"expected_revision": self.draft["revision"],
            "segment_id": "seg-1", "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": "ally-01"})
        person = d["voice_feedback"]["participants"][0]
        self.assertEqual((person["human_confirmed_segments"], person["effective_references"], person["automatic_candidates"]), (1, 1, 1))
        self.assertIsNone(person["accuracy"])
        self.assertEqual(d["last_annotation_impact"]["added_candidates"], 1)
        reloaded = self.store.get(d["draft_id"])
        self.assertEqual(reloaded["last_annotation_impact"], d["last_annotation_impact"])
        self.assertEqual(len(reloaded["annotation_impacts"]), 1)
        confirmed = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"],
            "segment_id": "seg-2", "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": "ally-01"})
        self.assertTrue(any(c["change_type"] == "CONFIRMED_CANDIDATE" for c in confirmed["last_annotation_impact"]["changes"]))
        self.assertEqual(confirmed["last_annotation_impact"]["withdrawn_candidates"], 1)
        self.assertEqual(fingerprint(self.source), self.before)

    def test_timing_is_local_and_new_submission_preserves_old_frozen_result(self):
        d = self.timing(self.draft)
        self.assertEqual([s["status"] for s in d["audio_timing"]["segments"]], ["USER_CHECKED", "UNVERIFIED"])
        self.assertFalse(d["audio_timing"]["whole_recording_verified"])
        self.assertEqual(d["segments"], self.draft["segments"])
        first = self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        check = validate_handoff(first["handoff_path"], self.root)
        self.assertEqual(check["status"], "PASS", check)
        self.assertEqual(check["snapshots"]["audio-timing-review"]["checks"][0]["status"], "MATCHED")
        self.assertIn("AUDIO_TIMING_UNVERIFIED", str(check["manifest"]["coverage_and_gaps"]))
        previous_bytes = Path(first["handoff_path"]).read_bytes()
        changed = self.timing(d, "MISMATCH", note="fixture mismatch")
        self.assertEqual(changed["audio_timing"]["segments"][0]["status"], "ISSUE")
        second = self.store.submit(d["draft_id"], {"expected_revision": changed["revision"]})
        self.assertNotEqual(first["submission_id"], second["submission_id"])
        self.assertEqual(Path(first["handoff_path"]).read_bytes(), previous_bytes)
        self.assertEqual(validate_handoff(first["handoff_path"], self.root)["status"], "PASS")
        self.assertEqual(fingerprint(self.source), self.before)
        timing_path = Path(second["directory"]) / "audio-timing-review.json"
        timing_path.write_text("{}", encoding="utf-8")
        self.assertEqual(validate_handoff(second["handoff_path"], self.root)["status"], "HOLD_INVALID_HANDOFF")

    def test_legacy_optional_snapshot_and_read_only_view(self):
        draft_path = self.store.directory(self.draft["draft_id"]) / "draft.json"
        raw = json.loads(draft_path.read_text(encoding="utf-8"))
        raw.pop("voice_feedback", None)
        raw.pop("audio_timing", None)
        atomic_json(draft_path, raw)
        before_bytes = draft_path.read_bytes()
        self.assertIn("voice_feedback", self.store.get(raw["draft_id"]))
        self.assertEqual(draft_path.read_bytes(), before_bytes)
        result = self.store.submit(raw["draft_id"], {"expected_revision": raw["revision"]})
        path = Path(result["handoff_path"])
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["prepared_artifacts"].pop("audio-timing-review")
        atomic_json(path, manifest)
        atomic_json(path.parent / "COMPLETE.json", {"submission_id": manifest["submission_id"], "manifest_sha256": file_hash(path)})
        self.assertEqual(validate_handoff(path, self.root)["status"], "PASS")

    def test_timing_rejects_stale_revision_global_scope_and_tampered_clip(self):
        checked = self.timing(self.draft)
        with self.assertRaises(PrepError):
            self.timing(self.draft)
        with self.assertRaises(PrepError):
            self.timing(checked, verification_scope="WHOLE_SOURCE")
        clip = Path(self.draft["segments"][0]["clip_path"])
        with clip.open("ab") as f:
            f.write(b"changed")
        self.assertEqual(self.store.get(checked["draft_id"])["audio_timing"]["segments"][0]["status"], "STALE")
        with self.assertRaises(PrepError) as raised:
            self.timing(checked)
        self.assertEqual(raised.exception.code, "CLIP_CHANGED")
        self.assertEqual(len(self.store.get(checked["draft_id"])["timing_checks"]), 1)

    def test_config_change_is_not_attributed_to_the_next_annotation(self):
        d = self.draft
        d["segments"][1]["embedding"] = [.7, .7]
        self.store._map(d)
        self.store._save(d)
        d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "seg-1",
            "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": "ally-01"})
        self.assertEqual(d["speaker_map"]["counts"]["automatic_candidates"], 0)
        self.store.config["similarity_threshold"] = .6
        changed = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "seg-1",
            "action": "CORRECT_TEXT", "text_corrected": "corrected fixture text"})
        self.assertEqual(changed["speaker_map"]["counts"]["automatic_candidates"], 1)
        self.assertEqual(changed["last_annotation_impact"]["added_candidates"], 0)
        self.assertEqual(changed["last_annotation_impact"]["changes"], [])

    def test_http_timing_endpoint_checks_session_and_revision(self):
        server = LocalServer(("127.0.0.1", 0), self.root)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(headers, revision):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                conn.request("POST", f"/api/drafts/{self.draft['draft_id']}/timing-checks",
                    json.dumps({"expected_revision": revision, "segment_id": "seg-1", "status": "MATCHED"}),
                    {"Content-Type": "application/json", **headers})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()
        self.assertEqual(request({}, self.draft["revision"])[0], 403)
        status, result = request({"X-Prep-Token": server.token}, self.draft["revision"])
        self.assertEqual(status, 200, result)
        self.assertEqual(result["audio_timing"]["segments"][0]["status"], "USER_CHECKED")
        self.assertEqual(request({"X-Prep-Token": server.token}, self.draft["revision"])[0], 409)


if __name__ == "__main__":
    unittest.main()
