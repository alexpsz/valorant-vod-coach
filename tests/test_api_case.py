"""Synthetic media -> frozen handoff -> real tools -> fake model -> local report."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import unittest
from unittest.mock import patch
import uuid

from valorant_prep.contracts import PrepError, atomic_json, default_context, fingerprint
from valorant_prep.handoff import freeze_handoff
from valorant_prep.media import register_source
from valorant_analysis import case_api
from valorant_analysis.runtime import check_run

ROOT = Path(__file__).resolve().parents[1]
FFMPEG = os.environ.get("VALORANT_TEST_FFMPEG") or shutil.which("ffmpeg")
FFPROBE = os.environ.get("VALORANT_TEST_FFPROBE") or shutil.which("ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE, "Synthetic API integration needs explicit FFmpeg/ffprobe")
class ApiCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = ROOT / "work/vod-runs" / ("api-case-tests-" + uuid.uuid4().hex[:10])
        cls.root = cls.base / "project"
        cls.root.mkdir(parents=True)
        for folder in (".agents", "docs"):
            shutil.copytree(ROOT / folder, cls.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copyfile(ROOT / "AGENTS.md", cls.root / "AGENTS.md")
        cls.source = cls.base / "synthetic-source.mkv"
        subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24:duration=4",
                        "-c:v", "ffv1", str(cls.source)], check=True, capture_output=True)
        cls.source_before = fingerprint(cls.source)

    def setUp(self):
        self.profile = {"id": "fixture", "label": "Synthetic model", "provider": "ollama",
            "endpoint": "http://127.0.0.1:11434", "model": "fixture-vision", "deployment": "local",
            "api_key_env": None, "capabilities": {"declared": {"text": True, "image": True,
                "multi_image": True, "json_schema": True, "audio": False, "video": False}}}
        atomic_json(self.root / "config/analysis.local.json", {"schema_version": "valorant-analysis-config.v1", "profiles": [self.profile]})
        with patch("valorant_prep.media.executable", return_value=FFPROBE):
            source = register_source(self.root, str(self.source), "pov")
        draft_id = "prep-" + uuid.uuid4().hex[:10]
        self.prep = self.root / "work/vod-runs" / draft_id
        self.prep.mkdir(parents=True)
        draft = {"draft_id": draft_id, "revision": 1, "context": default_context(),
            "processing": {"status": "READY", "gaps": []}, "sources": [source], "segments": [],
            "annotations": [], "timing_checks": [], "speaker_map": {"revision": 1, "assignments": [], "counts": {}}}
        self.submission = freeze_handoff(self.root, self.prep, draft)
        self.handoff = Path(self.submission["handoff_path"])
        self.handoff_before = self.handoff.read_bytes()
        self.sent = []

    def tearDown(self):
        self.assertEqual(fingerprint(self.source), self.source_before)
        self.assertEqual(self.handoff.read_bytes(), self.handoff_before)

    def prepare(self):
        return case_api.prepare_case(self.root, self.handoff, profile_id="fixture", start_ms=1000,
            end_ms=2000, video_stream_index=0, sampling_fps=4, tools={"ffmpeg": FFMPEG, "ffprobe": FFPROBE})

    def confirm_probe(self):
        with patch("valorant_analysis.providers.probe", return_value={"status": "OK", "protocol_probe": "PASS"}):
            case_api.probe_profile(self.root, "fixture")

    def result_data(self, job):
        packet = json.loads(Path(job["packet_path"]).read_text(encoding="utf-8"))
        item = packet["images"][0]
        t, eid = item["actual_source_ms"], item["evidence_id"]
        return {"title": "Synthetic case <script>alert(1)</script>",
            "observations": [{"id": "obs1", "status": "OBSERVED", "text": "Synthetic visible color pattern.",
                "evidence_ids": [eid], "start_ms": t, "end_ms": t, "requires_native_timing": False}],
            "decision": "Synthetic decision; not a gameplay claim.", "execution": "Not assessed.",
            "outcome": "Not assessed.", "uncertainty": ["Synthetic-only test."], "alternatives": [],
            "training": [{"action": "Synthetic practice", "trigger": "Synthetic condition", "success_metric": "Synthetic criterion",
                "dose": "One trial", "stop_condition": "After trial", "evidence_ids": [eid]}], "causal_gaps": []}

    def transport(self, job, on_send=None):
        data = self.result_data(job)
        def send(method, url, headers, body, timeout, max_response_bytes):
            if url.endswith("/api/show"):
                return {"details": {"format": "gguf"}, "model_info": {"general.architecture": "fixture"}}
            payload = json.loads(body)
            self.sent.append(payload)
            if on_send:
                on_send(payload)
            output = data if "title" in payload["format"]["properties"] else {
                "factual_consistency": "PASS", "tactical_validity": "PASS", "teaching_usefulness": "PASS", "findings": []}
            return {"model": "fixture-vision", "done": True, "done_reason": "stop",
                    "message": {"content": json.dumps(output)}, "prompt_eval_count": 100, "eval_count": 50}
        return send

    def execute(self, job, **kwargs):
        return case_api.execute_case(self.root, job["run_path"], plan_sha256=job["plan_sha256"],
            approve_transfer=True, transport=kwargs.pop("transport", self.transport(job)), **kwargs)

    def test_real_media_to_two_calls_report_and_no_private_paths_in_payload(self):
        job = self.prepare()
        self.assertEqual(job["state"], "AWAITING_CONSENT")
        self.assertEqual(job["plan"]["image_count"], 4)
        self.assertEqual(check_run(job["run_path"], self.root)["status"], "PASS")
        self.confirm_probe()
        result = self.execute(job)
        self.assertEqual(result["state"], "EXPERIMENTAL_CASE_READY", result)
        self.assertEqual(len(self.sent), 2)
        wire = json.dumps(self.sent)
        self.assertNotIn(str(self.source), wire)
        self.assertNotIn(str(self.root), wire)
        self.assertNotIn("PROJECT_MEMORY", wire)
        report = Path(result["report_path"]).read_text(encoding="utf-8")
        self.assertIn("&lt;script&gt;", report)
        self.assertNotIn("<script>", report)
        self.assertIn("data:image/jpeg;base64,", report)
        self.assertFalse(result["external_publication"])
        with self.assertRaises(PrepError):
            self.execute(job)
        self.assertEqual(len(self.sent), 2)

    def test_protocol_probe_and_exact_consent_required_before_send(self):
        job = self.prepare()
        case_api._protocol_path(self.root, self.profile).unlink(missing_ok=True)
        with self.assertRaises(PrepError) as held:
            self.execute(job)
        self.assertEqual(held.exception.code, "HOLD_PROTOCOL_PROBE_REQUIRED")
        self.confirm_probe()
        with self.assertRaises(PrepError):
            case_api.execute_case(self.root, job["run_path"], plan_sha256="wrong", approve_transfer=True, transport=self.transport(job))
        self.assertEqual(self.sent, [])

    def test_evidence_change_blocks_before_provider_call(self):
        job = self.prepare()
        self.confirm_probe()
        packet = json.loads(Path(job["packet_path"]).read_text(encoding="utf-8"))
        path = Path(packet["images"][0]["path"])
        data = path.read_bytes()
        path.write_bytes(data + b"changed")
        with self.assertRaises(PrepError):
            self.execute(job)
        path.write_bytes(data)
        self.assertEqual(self.sent, [])

    def test_pause_after_draft_resumes_without_resending_draft(self):
        job = self.prepare()
        self.confirm_probe()
        cancel = threading.Event()
        result = self.execute(job, cancel_event=cancel, transport=self.transport(job, lambda _: cancel.set()))
        self.assertEqual(result["state"], "PAUSED")
        self.assertEqual(len(self.sent), 1)
        cancel.clear()
        result = self.execute(job, cancel_event=cancel)
        self.assertEqual(result["state"], "EXPERIMENTAL_CASE_READY")
        self.assertEqual(len(self.sent), 2)

    def test_uncertain_request_is_not_automatically_retried(self):
        job = self.prepare()
        self.confirm_probe()
        def uncertain(*args, **kwargs):
            self.sent.append("attempt")
            raise RuntimeError("connection outcome unknown")
        with patch("valorant_analysis.providers.generate", uncertain):
            result = self.execute(job)
        self.assertEqual(result["state"], "HOLD_REQUEST_OUTCOME_UNKNOWN")
        with self.assertRaises(PrepError):
            self.execute(job)
        self.assertEqual(len(self.sent), 1)

    def test_second_process_reloads_after_acquiring_lock(self):
        job = self.prepare()
        self.confirm_probe()
        real_job = case_api._job
        stale = copy.deepcopy(job)
        calls = 0
        def delayed_snapshot(root, run_path):
            nonlocal calls
            calls += 1
            if calls == 1:
                result = self.execute(job)
                self.assertEqual(result["state"], "EXPERIMENTAL_CASE_READY")
                return Path(job["run_path"]).parent / "api-job.json", stale
            return real_job(root, run_path)
        # Deliver a pre-completion snapshot to a competing process, then acquire the now-free lock.
        with patch.object(case_api, "_job", side_effect=delayed_snapshot):
            with self.assertRaises(PrepError) as held:
                self.execute(job)
        self.assertEqual(held.exception.code, "API_JOB_NOT_READY")
        self.assertEqual(len(self.sent), 2)

    def test_tampered_draft_cannot_enter_review_request(self):
        job = self.prepare()
        self.confirm_probe()
        real_check = check_run
        def alter_before_review(run_path, root):
            draft = Path(run_path).parent / "api-draft.json"
            if draft.is_file():
                draft.write_text('{"status":"OK","data":{"injected":"private-extra"}}', encoding="utf-8")
            return real_check(run_path, root)
        # First check after draft completion sees and rejects the changed checkpoint before its upload.
        with patch("valorant_analysis.runtime.check_run", side_effect=alter_before_review):
            with self.assertRaises(PrepError):
                self.execute(job)
        self.assertEqual(len(self.sent), 1)

    def test_narrowing_and_stream_selection_are_explicit(self):
        with self.assertRaises(PrepError):
            case_api.prepare_case(self.root, self.handoff, profile_id="fixture", start_ms=0, end_ms=31000,
                video_stream_index=0, sampling_fps=4)
        with self.assertRaises(PrepError):
            case_api.prepare_case(self.root, self.handoff, profile_id="fixture", start_ms=0, end_ms=1000,
                video_stream_index=1, sampling_fps=4)
        self.assertEqual(self.sent, [])

    def test_prompt_primary_entry_has_safe_array_and_shared_tools(self):
        prompt = self.submission["prompt"]
        self.assertIn('"valorant_analysis", "start"', prompt)
        self.assertIn("extract_dense_evidence.py", prompt)
        self.assertIn("freeze-pov", prompt)
        self.assertIn("Antigravity", prompt)
        self.assertIn("Claude Code", prompt)
        self.assertNotIn("{{", prompt)
        self.assertEqual(self.submission["source_options"][0]["video_streams"], [0])

    def test_unknown_config_version_or_keys_cannot_enable_profile(self):
        path = self.root / "config/analysis.local.json"
        for value in ({"schema_version": "v2", "profiles": [self.profile]},
                      {"schema_version": "valorant-analysis-config.v1", "profiles": [self.profile], "auto_upload": True},
                      [self.profile]):
            atomic_json(path, value)
            with self.assertRaises(PrepError) as held:
                case_api.read_profiles(self.root)
            self.assertEqual(held.exception.code, "INVALID_ANALYSIS_CONFIG")


if __name__ == "__main__":
    unittest.main()
