"""Real FFmpeg on tiny public synthetic inputs, never coaching-quality acceptance.

Every generated source, derivative and test project stays in ignored work. The
synthetic recordings live outside the nested test project that consumes them.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_decision_runtime import case_fixture
from valorant_prep.contracts import default_context, fingerprint
from valorant_prep.handoff import freeze_handoff
from valorant_analysis.case_api import _media_command
from valorant_analysis.contracts import AnalysisError, read_json, sha256, write_json
from valorant_analysis.decision_media import execute_evidence
from valorant_analysis.decision_runtime import (check_cases, evidence_page, record_evidence_result,
    request_evidence, submit_case)
from valorant_analysis.runtime import (check_run, create_packet, freeze_pov, load_run,
    open_replay, record_content_review, start_run)

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(".agents/skills/valorant-vod-coach/scripts")


class DecisionMediaIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tools = {name: os.environ.get("VALORANT_TEST_" + name.upper()) for name in ("ffmpeg", "ffprobe")}
        if not all(value and Path(value).is_file() for value in cls.tools.values()):
            raise unittest.SkipTest("HOLD_MEDIA_RUNTIME: set explicit VALORANT_TEST_FFMPEG and VALORANT_TEST_FFPROBE; no downloads")
        work = ROOT / "work/vod-runs"
        work.mkdir(parents=True, exist_ok=True)
        cls.temporary = tempfile.TemporaryDirectory(prefix="decision-integration-", dir=work)
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.base = Path(cls.temporary.name)
        cls.source_path = cls.base / "synthetic four streams.mkv"
        subprocess.run([cls.tools["ffmpeg"], "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            "-f", "lavfi", "-i", "testsrc2=size=160x96:rate=60:duration=5",
            "-f", "lavfi", "-i", "testsrc2=size=128x72:rate=30:duration=5",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=5",
            "-map", "0:v:0", "-map", "1:v:0", "-map", "2:a:0", "-map", "3:a:0",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", "-t", "5", str(cls.source_path)],
            capture_output=True, check=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        cls.source_before = fingerprint(cls.source_path)
        cls.replay_path = cls.base / "synthetic replay.mkv"
        shutil.copyfile(cls.source_path, cls.replay_path)
        cls.replay_before = fingerprint(cls.replay_path)

    def setUp(self):
        self.root = self.base / self._testMethodName
        self.prep = self.root / "work/vod-runs/prep-synthetic"
        self.prep.mkdir(parents=True)
        for relative in ("AGENTS.md", ".agents/skills/valorant-vod-coach/SKILL.md",
                         ".agents/skills/valorant-vod-coach/references/evidence-policy.md",
                         "docs/design/templates/agent-analysis-handoff.prompt.md"):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("Synthetic test contract only; no gameplay or human review.\n---\nReview {{HANDOFF_PATH}}\n", encoding="utf-8")
        (self.root / SCRIPTS).mkdir(parents=True)
        for name in ("capability_gate.py", "media_provenance.py", "probe_media.py",
                     "extract_evidence.py", "extract_dense_evidence.py", "build_coarse_index.py"):
            shutil.copyfile(ROOT / SCRIPTS / name, self.root / SCRIPTS / name)
        self.sources = []
        for role, path in (("pov", self.source_path), ("replay", self.replay_path)):
            folder = self.prep / ("probe-" + role)
            _media_command(self.root, "probe_media.py", ["--source", str(path), "--output-dir", str(folder)], folder, self.tools)
            manifest, tracks = read_json(folder / "source-manifest.json"), read_json(folder / "track-map.json")
            self.sources.append({"source_id": role, "role": role, "path": str(path),
                "fingerprint": fingerprint(path), "duration_ms": manifest["container"]["duration_ms"],
                "streams": [{"index": t["backend_track_id"], "codec_type": t["type"]} for t in tracks["tracks"]]})
        draft = {"draft_id": "prep-synthetic", "revision": 1, "context": default_context(),
                 "processing": {"status": "READY", "gaps": []}, "sources": self.sources,
                 "segments": [], "annotations": [], "timing_checks": [],
                 "speaker_map": {"revision": 1, "assignments": [], "counts": {}}}
        self.handoff = Path(freeze_handoff(self.root, self.prep, draft)["handoff_path"])
        self.handoff_before = sha256(self.handoff)
        self.run = Path(start_run(self.handoff, self.root)["run_path"])
        self.seed = self.seed_packet()
        self.case = self.case_for(self.seed)
        self.first_revision = submit_case(self.run, self.case, self.root)

    def tearDown(self):
        self.assertEqual(fingerprint(self.source_path), self.source_before)
        self.assertEqual(fingerprint(self.replay_path), self.replay_before)
        self.assertEqual(sha256(self.handoff), self.handoff_before)

    def seed_packet(self):
        media = self.prep / "probe-pov"
        manifest = read_json(media / "source-manifest.json")
        request = {"schema_version": "valorant-vod-dense-evidence-request.v1",
                   "source_id": manifest["source"]["source_id"], "video_stream_index": 0,
                   "sampling_fps": 4, "image_format": "png", "max_width": None,
                   "max_frames": 2, "include_audio": False,
                   "events": [{"event_id": "event-1", "round_id": "R1", "window_start_ms": 1000,
                               "window_end_ms": 1500, "reason": "Seed a synthetic observation"}]}
        request_path = self.prep / "seed-request.json"
        write_json(request_path, request)
        _media_command(self.root, "extract_dense_evidence.py", ["--source-manifest", str(media / "source-manifest.json"),
            "--track-map", str(media / "track-map.json"), "--request", str(request_path), "--output-dir", str(media)], media, self.tools)
        return create_packet(self.run, {"packet_id": "packet-pov", "source_id": "pov", "window_ms": [1000, 1500],
            "source_manifest_path": str(media / "source-manifest.json"), "track_map_path": str(media / "track-map.json"),
            "video_stream_index": 0, "ledger_paths": [str(media / "dense-event-windows.jsonl")]}, self.root)

    @staticmethod
    def case_for(packet):
        case = case_fixture()
        image = next(i for i in packet["images"] if i["actual_source_ms"] == 1000)
        ref = {"packet_id": packet["packet_id"], "evidence_id": image["evidence_id"]}
        case["identities"][0]["evidence_refs"] = [ref]
        case["observations"][0]["evidence_refs"] = [ref]
        case["observations"][0]["view_declaration"]["reviewer"] = "Synthetic programmatic fixture; no human gameplay inspection"
        return case

    def question(self, request_id="q1", **changes):
        request = {"request_id": request_id, "case_id": "case-1", "event_id": "event-1", "source_id": "pov",
                   "window_ms": [500, 2000], "modality": "VISUAL", "sampling": "DENSE", "page_size": 3,
                   "purpose": "VERIFY_OBSERVATION", "question": "Is the synthetic cue readable at its actual source time?",
                   "observation_ids": ["obs-1"], "explanation_ids": []}
        request.update(changes)
        return request_evidence(self.run, request, self.root)

    def assert_hold(self, code, operation):
        with self.assertRaises(AnalysisError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)

    def test_dense_closed_loop_paging_revision_freeze_replay_and_review_stale(self):
        request_id = "q" * 80
        self.question(request_id)
        extracted = execute_evidence(self.run, request_id, self.root, video_stream_index=0, tools=self.tools)
        self.assertEqual(extracted["status"], "EXTRACTED", extracted)
        self.assertLessEqual(len(extracted["result_id"]), 80)
        packet = read_json(next(p["path"] for p in load_run(self.run, self.root)["packets"]
                                if p["packet_id"] == extracted["packet_ids"][0]))
        self.assertEqual(packet["window_ms"], [500, 2000])
        self.assertEqual(len(packet["images"]), 6)
        self.assertEqual({i["round_id"] for i in packet["images"]}, {"R1"})
        page = evidence_page(self.run, {"request_id": request_id}, self.root)
        self.assertEqual(page["viewed"], "NOT_DECLARED")
        self.assertEqual(page["readability"], "NOT_DECLARED")
        self.assertEqual(page["source_window_ms"], [500, 2000])
        self.assertEqual(page["image_count"], 3)
        self.assertLessEqual(len(page["page_id"]), 80)
        from PIL import Image
        for frame in page["images"]:
            with Image.open(frame["path"]) as image:
                image.load()
                self.assertEqual(image.size, (160, 96))
            self.assertEqual((frame["width"], frame["height"]), (160, 96))
            self.assertEqual(frame["size_bytes"], Path(frame["path"]).stat().st_size)
        record_evidence_result(self.run, {"result_id": "synthetic-view", "request_id": request_id,
            "status": "VIEW_DECLARATION", "page_id": page["page_id"], "viewed": True, "readable": True,
            "reviewer": "Synthetic programmatic image decode declaration; no gameplay evaluator",
            "reason": "Test image pixels decoded; this does not assess tactical or teaching quality."}, self.root)
        next_page = evidence_page(self.run, {"request_id": request_id, "cursor": page["next_cursor"],
                                  "snapshot_sha256": page["snapshot_sha256"]}, self.root)
        self.assertEqual(next_page["image_count"], 3)
        self.assertIsNone(next_page["next_cursor"])
        self.assertFalse(next_page["overlap_previous"])
        self.assert_hold("HOLD_PAGE_STALE", lambda: evidence_page(self.run,
            {"request_id": request_id, "cursor": 3, "snapshot_sha256": "0" * 64}, self.root))
        revised = self.case_for(packet)
        revised.update(revision=2, previous_revision_sha256=self.first_revision["receipt"]["sha256"],
                       revision_reason="Bind newly extracted synthetic frame; no wider coaching claim")
        second = submit_case(self.run, revised, self.root)
        report = self.run.parent / "synthetic-review.txt"
        report.write_text("Synthetic sampled cue only; no real report, gameplay, or coaching acceptance.\n", encoding="utf-8")
        review = {"reviewer": "Synthetic self-review declaration", "checked_case_ids": ["case-1"],
                  "artifact_paths": [str(report)], "decisions": {key: {"status": "UNVERIFIED", "findings": "Synthetic mechanics only"}
                    for key in ("factual_consistency", "tactical_validity", "teaching_usefulness")}}
        record_content_review(self.run, review, self.root)
        revised.update(revision=3, previous_revision_sha256=second["receipt"]["sha256"],
                       revision_reason="Scope correction makes the prior content review stale")
        submit_case(self.run, revised, self.root)
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_REVIEW_STALE")
        record_content_review(self.run, review, self.root)
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")
        assessment = self.run.parent / "assessment.json"
        write_json(assessment, {"packet_ids": [p["packet_id"] for p in load_run(self.run, self.root)["packets"]],
                                "judgment": "Synthetic mechanics only; substantive coaching not assessed."})
        freeze_pov(self.run, assessment, self.root)
        self.assert_hold("HOLD_POV_FROZEN", lambda: submit_case(self.run, revised, self.root))
        open_replay(self.run, self.root)
        self.question("replay-question", source_id="replay")
        replay = execute_evidence(self.run, "replay-question", self.root, video_stream_index=0, tools=self.tools)
        self.assertEqual(replay["status"], "EXTRACTED", replay)
        final = load_run(self.run, self.root)
        self.assertEqual(final["scope"], "paired-complete-share")
        self.assertEqual(final["acceptance"], "NOT_ASSESSED")
        self.assertFalse(final["network_authorized"])
        self.assertEqual(check_cases(self.run, self.root)["status"], "PASS")

    def test_dense8_second_stream_and_native_first_stream_keep_actual_pts(self):
        self.question("dense8")
        dense = execute_evidence(self.run, "dense8", self.root, video_stream_index=1, sampling_fps=8, tools=self.tools)
        self.assertEqual(dense["status"], "EXTRACTED", dense)
        page = evidence_page(self.run, {"request_id": "dense8"}, self.root)
        self.assertEqual(page["total_image_count"], 12)
        self.assertEqual({i["stream_index"] for i in page["images"]}, {1})
        self.assertEqual({(i["width"], i["height"]) for i in page["images"]}, {(128, 72)})
        self.assertEqual({i["sampling"] for i in page["images"]}, {"DENSE"})
        # Exact half-open boundaries remain the caller's request. The shared
        # extractor must handle the endpoint; the adapter may not trim a window.
        self.question("native", sampling="NATIVE", window_ms=[1000, 1500], page_size=30)
        with patch("valorant_analysis.case_api._media_command") as command:
            self.assert_hold("HOLD_NATIVE_STREAM_UNSUPPORTED", lambda: execute_evidence(
                self.run, "native", self.root, video_stream_index=1, tools=self.tools))
            command.assert_not_called()
        native = execute_evidence(self.run, "native", self.root, video_stream_index=0, tools=self.tools)
        native_log = read_json(self.run.parent / "decision-media/native/media/extract_evidence.py.stdout.log")
        self.assertEqual(native["status"], "EXTRACTED", {"result": native, "extractor": native_log})
        self.assertEqual(read_json(self.run.parent / "decision-media/native/extractor-request.json")
                         ["events"][0]["window_end_ms"], 1500)
        page = evidence_page(self.run, {"request_id": "native"}, self.root)
        self.assertEqual(page["total_image_count"], 30)
        self.assertEqual({(i["width"], i["height"]) for i in page["images"]}, {(160, 96)})
        self.assertEqual({i["sampling"] for i in page["images"]}, {"NATIVE"})
        pts = [i["actual_pts_ms"] for i in page["images"]]
        self.assertEqual(pts[0], 1000)
        self.assertGreaterEqual(pts[-1], 1480)
        self.assertLess(pts[-1], 1500)
        self.assertEqual(pts, sorted(set(pts)))
        self.assertEqual(page["native_budget"]["total_ms"], 500)
        probe = read_json(self.run.parent / "decision-media/native/media/track-map.json")
        self.assertEqual([(t["backend_track_id"], t["type"]) for t in probe["tracks"]],
                         [(0, "video"), (1, "video"), (2, "audio"), (3, "audio")])


if __name__ == "__main__":
    unittest.main()
