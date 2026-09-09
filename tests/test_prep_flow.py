"""Meaningful local contract and HTTP checks; all fixtures stay in ignored work."""
from __future__ import annotations

import copy
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import unittest
from unittest.mock import patch
import uuid

from valorant_prep.contracts import PrepError, atomic_json, default_context, fingerprint, validate_context
from valorant_prep.handoff import validate_handoff
from valorant_prep.media import register_source
from valorant_prep.server import LocalServer
from valorant_prep.store import PrepStore

ROOT = Path(__file__).resolve().parents[1]
FFMPEG = Path(shutil.which("ffmpeg") or ROOT / ".tools/ffmpeg/bin/ffmpeg.exe")
FFPROBE = Path(shutil.which("ffprobe") or ROOT / ".tools/ffmpeg/bin/ffprobe.exe")


class PrepTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not FFMPEG.is_file() or not FFPROBE.is_file():
            raise unittest.SkipTest("FFmpeg/ffprobe required for synthetic media integration tests")
        cls.base = ROOT / "work/vod-runs" / ("prep-acceptance-" + uuid.uuid4().hex[:8])
        cls.root = cls.base / "project"
        cls.root.mkdir(parents=True)
        for name in ("docs/design/templates/agent-analysis-handoff.prompt.md", ".agents/skills/valorant-vod-coach/SKILL.md"):
            target = cls.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, target)
        cls.source = cls.base / "source.mkv"
        if FFMPEG.is_file():
            subprocess.run([str(FFMPEG), "-v", "error", "-f", "lavfi", "-i", "color=size=160x90:rate=10:duration=2",
                "-f", "lavfi", "-i", "sine=frequency=300:duration=2", "-f", "lavfi", "-i", "sine=frequency=900:duration=2",
                "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "ffv1", "-c:a", "pcm_s16le", str(cls.source)],
                check=True, capture_output=True)

    def setUp(self):
        self.store = PrepStore(self.root)
        self.addCleanup(self.store.close)

    def registered(self):
        if not self.source.exists():
            self.skipTest("Local FFmpeg unavailable")
        d = self.store.create()
        with patch("valorant_prep.media.executable", return_value=str(FFPROBE)):
            return self.store.update(d["draft_id"], {"expected_revision": d["revision"], "context": d["context"],
                "sources": [{"role": "pov", "path": str(self.source)}]})

    def test_source_streams_immutable_and_unknown_context_handoff(self):
        before = fingerprint(self.source)
        d = self.registered()
        self.assertEqual([s["index"] for s in d["sources"][0]["streams"] if s["codec_type"] == "audio"], [1, 2])
        result = self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        checked = validate_handoff(result["handoff_path"], self.root)
        self.assertEqual(checked["status"], "PASS", checked)
        self.assertEqual(checked["manifest"]["analysis_status"], "NOT_STARTED")
        self.assertEqual(result["preparation_status"], "READY_FOR_AGENT_WITH_GAPS")
        self.assertNotIn("{{", result["prompt"])
        self.assertIn(str(self.root), result["prompt"])
        self.assertEqual(fingerprint(self.source), before)
        self.assertFalse(any(Path(result["directory"]).glob("*.mkv")))
        self.assertNotIn("alignment", checked["snapshots"])

    def test_submit_idempotent_old_snapshot_stays_fixed_after_edit(self):
        d = self.registered()
        first = self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        repeat = self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        self.assertEqual(first, repeat)
        c = copy.deepcopy(d["context"])
        c["focus"] = "新的关注点"
        edited = self.store.update(d["draft_id"], {"expected_revision": d["revision"], "context": c})
        second = self.store.submit(d["draft_id"], {"expected_revision": edited["revision"]})
        self.assertNotEqual(first["submission_id"], second["submission_id"])
        checked = validate_handoff(first["handoff_path"], self.root)
        self.assertEqual(checked["status"], "PASS")
        self.assertEqual(checked["snapshots"]["match-context"]["focus"], "")
        self.assertEqual(len(self.store.get(d["draft_id"])["submissions"]), 2)

    def test_stale_revision_processing_and_mixed_mapping_rejected(self):
        d = self.registered()
        with self.assertRaises(PrepError):
            self.store.submit(d["draft_id"], {"expected_revision": 1})
        d["processing"]["status"] = "PROCESSING"
        self.store._save(d)
        with self.assertRaises(PrepError):
            self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        d["processing"]["status"] = "READY"
        d["speaker_map"]["revision"] = -1
        self.store._save(d)
        with self.assertRaises(PrepError):
            self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})

    def test_tampered_snapshot_incomplete_package_and_broken_derived_block(self):
        d = self.registered()
        result = self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        directory = Path(result["directory"])
        context_path = directory / "match-context.json"
        context_path.write_text("{}", encoding="utf-8")
        checked = validate_handoff(result["handoff_path"], self.root)
        self.assertEqual(checked["status"], "HOLD_INVALID_HANDOFF")
        with self.assertRaises(PrepError):
            self.store.submit(d["draft_id"], {"expected_revision": d["revision"]})
        d2 = self.registered()
        d2["audio_manifest"] = {"pcm_path": str(self.root / "work/vod-runs/absent.wav")}
        self.store._save(d2)
        with self.assertRaises(PrepError):
            self.store.submit(d2["draft_id"], {"expected_revision": d2["revision"]})
        self.assertFalse(list((self.store.directory(d2["draft_id"]) / "handoffs").glob("sub-*/COMPLETE.json")))

    def test_source_registration_does_not_accept_project_or_duplicate_file(self):
        d = self.registered()
        with self.assertRaises(PrepError):
            self.store.update(d["draft_id"], {"expected_revision": d["revision"], "sources": [
                {"role": "pov", "path": str(self.source)}, {"role": "pov", "path": str(self.source)}]})
        with self.assertRaises(PrepError):
            register_source(self.root, str(self.root / "recording.mkv"), "pov")

    def test_side_changes_preserve_roster_and_independent_recording_start(self):
        c = default_context()
        c["initial_side"] = "ATTACK"
        c["half_states"] = {"first": "ATTACK", "second": "DEFENSE"}
        c["recording_start_state"]["pov"] = {"phase": "SECOND_HALF", "side": "DEFENSE", "round": 16}
        c["recording_start_state"]["replay"] = {"phase": "OVERTIME", "side": "ATTACK"}
        c["side_change_hints"] = [{"role": "replay", "round": 25, "side": "ATTACK"}]
        parsed = validate_context(c)
        self.assertEqual(parsed["participants"][0]["participant_id"], "ally-01")
        self.assertEqual(parsed["recording_start_state"]["pov"]["round"], 16)
        self.assertEqual(parsed["map"]["status"], "UNKNOWN")
        c["half_states"]["first"] = "DEFENSE"
        with self.assertRaises(PrepError):
            validate_context(c)

    def test_real_subprocess_audio_job_preserves_gap_and_can_submit(self):
        d = self.registered()
        self.store.config.update(ffmpeg=str(FFMPEG), ffprobe=str(FFPROBE))
        with patch.dict(os.environ, {"PYTHONPATH": str(ROOT)}):
            queued = self.store.prepare(d["draft_id"], {"expected_revision": d["revision"], "selections": [
                {"source_id": d["sources"][0]["source_id"], "stream_index": 2}]})
            self.assertEqual(queued["processing"]["status"], "PROCESSING")
            self.store.jobs[d["draft_id"]].result(timeout=30)
        done = self.store.get(d["draft_id"])
        self.assertEqual(done["processing"]["status"], "WITH_GAPS", done["processing"])
        self.assertEqual(done["processing"]["stage"], "complete")
        self.assertEqual(done["audio_manifest"]["sources"][0]["stream_index"], 2)
        self.assertTrue(any(g["stage"] == "asr" for g in done["processing"]["gaps"]))
        submitted = self.store.submit(d["draft_id"], {"expected_revision": done["revision"]})
        self.assertEqual(validate_handoff(submitted["handoff_path"], self.root)["status"], "PASS")

    def test_annotation_binding_and_single_confirmation_with_no_extra_labels(self):
        d = self.registered()
        s = d["sources"][0]
        from valorant_prep.speech.identity import anchor_reference
        segments = [{"segment_id": f"seg-{i}", "source_id": s["source_id"], "stream_index": 1,
             "source_window_ms": [i * 300, i * 300 + 200], "text_raw": "test fixture",
             "cluster_id": "c1", "source_fingerprint": s["fingerprint"], "evidence_version": "test.v1",
             "embedding": [1.0, 0.0], "embedding_model": "synthetic-test-only", "overlap": False,
             "source_types": ["HUMAN_COMMUNICATION"], "quality": {"reference_eligible": True}}
             for i in range(1, 4)]
        d["segments"] = segments
        self.store._map(d)
        self.store._save(d)
        updated = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "seg-1",
             "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": "ally-01", "sample_use": "CLEAN_REFERENCE"})
        self.assertEqual(len(updated["annotations"]), 1)
        self.assertEqual(updated["annotations"][0]["scope"], "THIS_MATCH_SIMILAR_SPEECH")
        self.assertEqual(updated["annotations"][0]["anchor_reference"]["source_fingerprint"], s["fingerprint"])
        result = self.store.submit(d["draft_id"], {"expected_revision": updated["revision"]})
        self.assertEqual(validate_handoff(result["handoff_path"], self.root)["status"], "PASS")

    def test_http_local_boundary_and_range(self):
        server = LocalServer(("127.0.0.1", 0), self.root)
        server.cached_capabilities = {"status": "TEST_ONLY"}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        self.addCleanup(conn.close)
        conn.request("GET", "/api/bootstrap")
        r = conn.getresponse()
        token = json.loads(r.read())["token"]
        self.assertEqual(r.status, 200)
        request_headers = {"Content-Type": "application/json", "X-Prep-Token": token}
        conn.request("POST", "/api/pick-file", "{}", request_headers)
        r = conn.getresponse()
        self.assertEqual(r.status, 410)
        self.assertEqual(json.loads(r.read())["error"]["code"], "PICKER_REPLACED")
        for _ in range(2):
            conn.request("POST", "/api/browse-files", json.dumps({"path": str(self.base)}), request_headers)
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertIn("source.mkv", [entry["name"] for entry in json.loads(r.read())["entries"]])
        for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            conn.request("GET", "/api/bootstrap", headers=headers)
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 403)
        conn.request("POST", "/api/drafts", "{}", {"Content-Type": "application/json"})
        r = conn.getresponse(); r.read()
        self.assertEqual(r.status, 403)
        # Reconnect after denied request; unread mutation bodies must not be parsed as a new request.
        conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
        conn.request("POST", "/api/drafts", "{}", {"Content-Type": "application/json", "X-Prep-Token": token})
        r = conn.getresponse(); d = json.loads(r.read())
        self.assertEqual(r.status, 201)
        with patch("valorant_prep.media.executable", return_value=str(FFPROBE)):
            d = server.store.update(d["draft_id"], {"expected_revision": d["revision"], "sources": [{"role": "pov", "path": str(self.source)}]})
        route = f"/media/{d['draft_id']}/{d['sources'][0]['source_id']}"
        conn.request("GET", route, headers={"Range": "bytes=5-14"})
        r = conn.getresponse(); data = r.read()
        self.assertEqual(r.status, 206)
        self.assertEqual(data, self.source.read_bytes()[5:15])
        conn.request("GET", route, headers={"Range": "bytes=99999999999-"})
        r = conn.getresponse(); r.read()
        self.assertEqual(r.status, 416)
        conn.request("GET", "/../AGENTS.md")
        r = conn.getresponse(); r.read()
        self.assertEqual(r.status, 404)
        conn.close()


if __name__ == "__main__":
    unittest.main()
