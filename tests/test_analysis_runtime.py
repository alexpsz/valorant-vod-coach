"""Synthetic contract tests. No real VOD, decoding, uploads or provider calls."""
from __future__ import annotations

import copy
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from valorant_prep.contracts import default_context, fingerprint
from valorant_prep.handoff import freeze_handoff
from valorant_analysis.contracts import AnalysisError, canonical_sha256, sha256, write_json
from valorant_analysis.harness_cli import main
from valorant_analysis.runtime import (check_run, create_packet, freeze_pov, load_run,
    open_replay, record_content_review, start_run)
from valorant_analysis import runtime as runtime_implementation

ROOT = Path(__file__).resolve().parents[1]


class AnalysisRuntimeTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / "work/vod-runs"
        work.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="analysis-runtime-test-", dir=work)
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root = base / "project"
        self.prep = self.root / "work/vod-runs/prep-test"
        self.prep.mkdir(parents=True)
        for relative in ("AGENTS.md", ".agents/skills/valorant-vod-coach/SKILL.md",
                         ".agents/skills/valorant-vod-coach/references/evidence-policy.md"):
            p = self.root / relative
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("Synthetic rules. No gameplay acceptance.\n", encoding="utf-8")
        self.scripts = self.root / ".agents/skills/valorant-vod-coach/scripts"
        self.scripts.mkdir()
        for name in ("build_coarse_index.py", "extract_evidence.py", "extract_dense_evidence.py", "media_provenance.py", "capability_gate.py"):
            (self.scripts / name).write_text("# Synthetic producer identity, never executed\n", encoding="utf-8")
        self.tools = {}
        for name in ("ffmpeg", "ffprobe"):
            p = self.root / ".tools" / (name + ".exe")
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"Synthetic tool identity, never executed")
            self.tools[name] = {"selected_path": str(p), "version_line": "synthetic-test-only",
                                "file_fingerprint": fingerprint(p)}
        p = self.root / "docs/design/templates/agent-analysis-handoff.prompt.md"
        p.parent.mkdir(parents=True)
        p.write_text("# Synthetic template\n---\nReview {{HANDOFF_PATH}}\n", encoding="utf-8")
        self.sources = []
        for role in ("pov", "replay"):
            p = base / ("synthetic-" + role + ".mkv")
            p.write_bytes(b"Synthetic stat-only source. Never decoded.")
            self.sources.append({"source_id": role, "path": str(p), "role": role,
                "fingerprint": fingerprint(p), "duration_ms": 5000,
                "streams": [{"index": 0, "codec_type": "video"}, {"index": 1, "codec_type": "audio"}]})
        self.source_stats = [fingerprint(Path(s["path"])) for s in self.sources]
        self.draft = {"draft_id": "prep-test", "revision": 1, "context": default_context(),
            "processing": {"status": "READY", "gaps": []}, "sources": self.sources,
            "segments": [], "annotations": [], "timing_checks": [],
            "speaker_map": {"revision": 1, "assignments": [], "counts": {}}}
        self.handoff = Path(freeze_handoff(self.root, self.prep, self.draft)["handoff_path"])
        self.handoff_hash = sha256(self.handoff)
        self.state = start_run(self.handoff, self.root)
        self.run = Path(self.state["run_path"])

    def tearDown(self):
        # Source-change tests restore size and mtime before teardown.
        self.assertEqual([fingerprint(Path(s["path"])) for s in self.sources], self.source_stats)
        self.assertEqual(sha256(self.handoff), self.handoff_hash)

    def evidence(self, role="pov", sampling="DENSE", **extra):
        source = next(s for s in self.sources if s["role"] == role)
        folder = self.prep / ("evidence-" + role + "-" + sampling)
        folder.mkdir(exist_ok=True)
        image = folder / "synthetic.png"
        # Deliberately opaque hash fixture. The runtime does not claim image decoding.
        image.write_bytes(b"synthetic image bytes")
        ledger = folder / "windows.jsonl"
        row = {"schema_version": "valorant-vod-evidence-window.v1", "source_id": role, "status": "PASS", "video_stream_index": 0,
            "source_fingerprint": source["fingerprint"], "event_id": "event-1", "round_id": "R1",
            "source_start_ms": 200, "sampling": {"fps": 4},
            "evidence_scope": "NATIVE_VISUAL_FRAMES" if sampling == "NATIVE" else "DENSE_CAUSAL_VISUAL_FRAMES",
            "coverage_integrity": {"status": "VERIFIED_COMPLETE_AGAINST_FFPROBE_PTS" if sampling == "NATIVE" else "VERIFIED_DENSE_SAMPLING_AGAINST_FFPROBE_PTS"},
            "assets": [{"path": image.name, "sha256": sha256(image), "evidence_id": "e-" + role,
                        "actual_pts_ms": 1200, "actual_source_ms": 1000,
                        "actual_pts": 1200, "time_base": "1/1000",
                        "native_resolution_verified": True, "interpolated": False}]}
        if sampling == "LOCATOR_ONLY":
            row["schema_version"] = "valorant-vod-coarse-index-row.v1"
            row["evidence_scope"] = "LOCATOR_ONLY"
            row["locator"] = {"actual_pts_ms": 1200, "actual_source_ms": 1000}
            row["asset"] = row.pop("assets")[0]
        row.update(extra)
        probe = folder / "source-manifest.json"
        source_stat = Path(source["path"]).stat()
        manifest = {"metadata_probe_status": "PASS", "source": {"source_id": role,
            "absolute_path": source["path"], **source["fingerprint"],
            "filesystem_device": source_stat.st_dev, "filesystem_inode": source_stat.st_ino},
            "container": {"start_ms": 200, "duration_ms": source["duration_ms"]}}
        track_map = {"source_id": role, "status": "PASS", "tracks": [{"type": "video", "backend_track_id": 0}]}
        track = folder / "track-map.json"
        write_json(probe, manifest)
        write_json(track, track_map)
        self.stamp(row, manifest, track_map, sampling)
        ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
        return {"packet_id": "packet-" + role, "source_id": role, "window_ms": [500, 1500],
                "ledger_paths": [str(ledger)], "source_manifest_path": str(probe),
                "track_map_path": str(track), "video_stream_index": 0}, image, ledger

    def stamp(self, row, manifest, track, sampling="DENSE"):
        name = {"DENSE": "extract_dense_evidence.py", "NATIVE": "extract_evidence.py", "LOCATOR_ONLY": "build_coarse_index.py"}[sampling]
        script = self.scripts / name
        helper = self.scripts / "media_provenance.py"
        identity = {"schema_version": "valorant-media-producer-identity.v1",
            "producer": {"DENSE": "dense", "NATIVE": "native", "LOCATOR_ONLY": "coarse"}[sampling],
            "script": {"path": script.relative_to(self.root).as_posix(), "sha256": sha256(script)},
            "helpers": [{"path": helper.relative_to(self.root).as_posix(), "sha256": sha256(helper)}],
            "source_manifest_sha256": canonical_sha256(manifest), "track_map_sha256": canonical_sha256(track),
            "source_fingerprint": {k: manifest["source"][k] for k in ("absolute_path", "size_bytes", "mtime_ns", "filesystem_device", "filesystem_inode")},
            "tools": self.tools, "extraction_config": {"video_stream_index": row["video_stream_index"], "fps": 4}}
        identity["fingerprint_sha256"] = canonical_sha256(identity)
        row["producer_identity"] = identity

    def packet(self, **kwargs):
        request, image, ledger = self.evidence(**kwargs)
        return create_packet(self.run, request, self.root), image, ledger

    def assessment(self):
        p = self.run.parent / "assessment.json"
        state = load_run(self.run, self.root)
        write_json(p, {"packet_ids": [entry["packet_id"] for entry in state["packets"]],
                       "judgment": "Synthetic scoped judgment; no gameplay claim."})
        return p

    def test_start_keeps_full_paired_scope_and_old_handoff_unchanged(self):
        self.assertEqual(self.state["scope"], "paired-complete-share")
        self.assertEqual(self.state["execution_mode"], "harness")
        self.assertFalse(self.state["network_authorized"])
        self.assertEqual(self.state["acceptance"], "NOT_ASSESSED")
        self.assertEqual(json.loads(self.handoff.read_text(encoding="utf-8"))["analysis_status"], "NOT_STARTED")
        self.assertTrue(self.run.is_relative_to(self.prep / "analysis"))
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")

    def test_only_explicit_case_scope_narrows_and_modes_are_separate(self):
        api = start_run(self.handoff, self.root, mode="api", scope="case-review")
        self.assertEqual(api["scope"], "case-review")
        self.assertTrue(api["scope_explicit"])
        self.assertEqual(api["execution_mode"], "api")
        self.assertFalse(api["network_authorized"])
        self.assertNotEqual(api["run_id"], self.state["run_id"])

    def test_changed_source_is_rejected_without_hashing_source(self):
        p = Path(self.sources[0]["path"])
        before = p.stat()
        os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        try:
            self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_INVALID_HANDOFF")
        finally:
            os.utime(p, ns=(before.st_atime_ns, before.st_mtime_ns))

    def test_changed_rules_invalidate_interpretation_run(self):
        (self.root / "AGENTS.md").write_text("Changed rules", encoding="utf-8")
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_RULES_CHANGED")

    def test_image_and_ledger_mutation_are_detected(self):
        packet, image, ledger = self.packet()
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")
        before = image.read_bytes()
        image.write_bytes(b"changed")
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_EVIDENCE_CHANGED")
        image.write_bytes(before)
        ledger.write_text(ledger.read_text() + "\n")
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_EVIDENCE_CHANGED")
        self.assertEqual(packet["coaching_acceptance"], "NOT_ASSESSED")

    def test_replay_blocked_until_actual_pov_freeze(self):
        request, _, _ = self.evidence("replay")
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_POV_REQUIRED")
        with self.assertRaises(AnalysisError):
            open_replay(self.run, self.root)
        self.packet()
        frozen = freeze_pov(self.run, self.assessment(), self.root)
        self.assertEqual(frozen["provenance"], "RECORDED_BEFORE_RUNTIME_REPLAY_ACCESS")
        open_replay(self.run, self.root)
        packet = create_packet(self.run, request, self.root)
        self.assertEqual(packet["information_scope"], "REPLAY_WORLD_STATE_ONLY")
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")

    def test_prior_replay_exposure_is_disclosed(self):
        state = start_run(self.handoff, self.root, replay_exposed=True)
        self.run = Path(state["run_path"])
        self.packet()
        frozen = freeze_pov(self.run, self.assessment(), self.root)
        self.assertEqual(frozen["provenance"], "RECONSTRUCTION_WITH_PRIOR_EXPOSURE")
        self.assertTrue(frozen["replay_previously_exposed"])

    def test_frozen_pov_cannot_change_or_take_new_packets(self):
        self.packet()
        freeze_pov(self.run, self.assessment(), self.root)
        request, _, _ = self.evidence()
        request["packet_id"] = "additional"
        with self.assertRaises(AnalysisError):
            create_packet(self.run, request, self.root)
        (self.run.parent / "pov-assessment.frozen.json").write_text("{}")
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_POV_ASSESSMENT_CHANGED")

    def test_claim_references_times_status_and_sampling_are_checked(self):
        base = {"claim_id": "c1", "status": "OBSERVED", "kind": "VISUAL_OBSERVATION",
                "source_id": "pov", "window_ms": [500, 1500], "evidence_ids": ["e-pov"],
                "statement": "Synthetic observation."}
        for mutate, code in (({"evidence_ids": ["missing"]}, "HOLD_DANGLING_EVIDENCE"),
                             ({"window_ms": [500, 999]}, "HOLD_INVALID_TIME"),
                             ({"status": "ACCEPTED"}, "HOLD_INVALID_CLAIM"),
                             ({"kind": "MECHANICS"}, "HOLD_NATIVE_EVIDENCE_REQUIRED"),
                             ({"kind": "AUDIBLE_CONTENT"}, "HOLD_AUDIO_EVIDENCE_REQUIRED")):
            with self.subTest(mutate=mutate):
                request, _, _ = self.evidence()
                request["claims"] = [{**base, **mutate}]
                with self.assertRaises(AnalysisError) as caught:
                    create_packet(self.run, request, self.root)
                self.assertEqual(caught.exception.code, code)
        request, _, _ = self.evidence()
        request["claims"] = [base]
        packet = create_packet(self.run, request, self.root)
        self.assertEqual(packet["claims"][0]["status"], "OBSERVED")
        self.assertEqual(packet["coaching_acceptance"], "NOT_ASSESSED")

    def test_native_evidence_can_support_timing_but_locator_cannot(self):
        claim = {"claim_id": "c1", "status": "OBSERVED", "kind": "TEMPORAL_ORDER", "source_id": "pov",
                 "window_ms": [500, 1500], "evidence_ids": ["e-pov"], "statement": "Synthetic ordering."}
        request, _, _ = self.evidence(sampling="LOCATOR_ONLY")
        request["claims"] = [claim]
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_NATIVE_EVIDENCE_REQUIRED")
        request, _, _ = self.evidence(sampling="NATIVE")
        request["claims"] = [claim]
        self.assertEqual(create_packet(self.run, request, self.root)["images"][0]["sampling"], "NATIVE")

    def test_path_escape_stream_mismatch_and_duplicate_packet_fail(self):
        request, image, ledger = self.evidence()
        row = json.loads(ledger.read_text())
        row["assets"][0]["path"] = self.sources[0]["path"]
        ledger.write_text(json.dumps(row) + "\n")
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_OUTPUT_PATH")
        request, _, _ = self.evidence(video_stream_index=1)
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_STREAM")
        self.packet()
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_OUTPUT_EXISTS")

    def test_frozen_binding_and_manifest_phase_tampering_rejected(self):
        state = json.loads(self.run.read_text(encoding="utf-8"))
        state["scope"] = "case-review"
        write_json(self.run, state)
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_RUN_CHANGED")
        write_json(self.run, self.state)
        state = copy.deepcopy(self.state)
        state["phase"] = "REPLAY"
        write_json(self.run, state)
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_POV_REQUIRED")

    def test_content_review_binds_actual_revision_without_acceptance_promotion(self):
        self.packet()
        report = self.run.parent / "report.md"
        report.write_text("# Synthetic draft\n", encoding="utf-8")
        review = {"reviewer": "Synthetic author review", "artifact_paths": [str(report)],
            "decisions": {key: {"status": "PASS", "findings": "Synthetic protocol record only."}
                for key in ("factual_consistency", "tactical_validity", "teaching_usefulness")}}
        receipt = record_content_review(self.run, review, self.root)
        self.assertEqual(receipt["acceptance"], "NOT_ASSESSED")
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")
        report.write_text("Revised draft")
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_REVIEW_STALE")
        record_content_review(self.run, review, self.root)
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")
        self.assertEqual(len(load_run(self.run, self.root)["content_reviews"]), 2)

    def test_additional_pov_continuation_preserves_frozen_initial_judgment(self):
        self.packet()
        freeze_pov(self.run, self.assessment(), self.root)
        frozen = self.run.parent / "pov-assessment.frozen.json"
        initial_hash = sha256(frozen)
        open_replay(self.run, self.root)
        request, _, _ = self.evidence()
        request["packet_id"] = "continuation-after-replay"
        packet = create_packet(self.run, request, self.root)
        self.assertEqual(packet["assessment_phase"], "POST_REPLAY_POV_RECONSTRUCTION")
        self.assertEqual(sha256(frozen), initial_hash)
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")

    def test_probe_alias_and_namespaced_dense_ids_bind_to_prepared_source(self):
        request, _, ledger = self.evidence()
        row = json.loads(ledger.read_text())
        row["source_id"] = "vod-extractor-id"
        row["assets"][0]["evidence_id"] = "vod-extractor-id:R01-entry:dense:000004"
        probe = ledger.parent / "source-manifest.json"
        manifest = json.loads(probe.read_text(encoding="utf-8"))
        manifest["source"]["source_id"] = "vod-extractor-id"
        write_json(probe, manifest)
        track_path = ledger.parent / "track-map.json"
        track = json.loads(track_path.read_text(encoding="utf-8"))
        track["source_id"] = "vod-extractor-id"
        write_json(track_path, track)
        self.stamp(row, manifest, track)
        ledger.write_text(json.dumps(row) + "\n")
        request["source_manifest_path"] = str(probe)
        packet = create_packet(self.run, request, self.root)
        self.assertEqual(packet["images"][0]["source_id"], "pov")
        self.assertEqual(packet["images"][0]["evidence_id"], "vod-extractor-id:R01-entry:dense:000004")
        self.assertEqual(check_run(self.run, self.root)["status"], "PASS")

    def test_unverified_or_missing_coverage_receipt_cannot_be_registered(self):
        for integrity in ({"status": "PASS"}, {}, {"status": "HOLD_NATIVE_FRAME_COVERAGE"}):
            request, _, _ = self.evidence(coverage_integrity=integrity)
            with self.assertRaises(AnalysisError) as caught:
                create_packet(self.run, request, self.root)
            self.assertEqual(caught.exception.code, "HOLD_EVIDENCE_INTEGRITY")

    def test_packet_and_claim_windows_exclude_the_end_timestamp(self):
        request, _, _ = self.evidence()
        request["window_ms"] = [500, 1000]
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_EVIDENCE_REQUIRED")
        request["window_ms"] = [500, 1500]
        request["claims"] = [{"claim_id": "end-boundary", "status": "OBSERVED", "kind": "VISUAL_OBSERVATION",
            "source_id": "pov", "window_ms": [500, 1000], "evidence_ids": ["e-pov"], "statement": "Synthetic."}]
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_INVALID_TIME")

    def test_source_clock_cannot_relocate_same_frame_to_another_time(self):
        request, _, ledger = self.evidence()
        row = json.loads(ledger.read_text())
        row["assets"][0]["actual_source_ms"] += 100
        ledger.write_text(json.dumps(row) + "\n")
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_SOURCE_CLOCK")

    def test_generating_code_and_tool_changes_invalidate_evidence(self):
        request, _, _ = self.evidence()
        producer = self.scripts / "extract_dense_evidence.py"
        before = producer.read_bytes()
        producer.write_bytes(b"changed producer")
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_RULES_CHANGED")
        newer = start_run(self.handoff, self.root)
        with self.assertRaises(AnalysisError) as caught:
            create_packet(newer["run_path"], request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_PRODUCER_CHANGED")
        producer.write_bytes(before)
        create_packet(self.run, request, self.root)
        tool = Path(self.tools["ffmpeg"]["selected_path"])
        tool.write_bytes(b"changed tool")
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_PRODUCER_CHANGED")

    def test_frozen_packet_basis_cannot_be_replaced_in_registry(self):
        self.packet()
        freeze_pov(self.run, self.assessment(), self.root)
        state = json.loads(self.run.read_text(encoding="utf-8"))
        state["packets"][0]["sha256"] = "0" * 64
        write_json(self.run, state)
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_POV_ASSESSMENT_CHANGED")

    def test_unstamped_legacy_requires_explicit_import_and_unverified_claims(self):
        request, _, ledger = self.evidence()
        row = json.loads(ledger.read_text())
        del row["producer_identity"]
        ledger.write_text(json.dumps(row) + "\n")
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_PRODUCER_IDENTITY_UNAVAILABLE")
        request["allow_legacy_evidence"] = True
        request["claims"] = [{"claim_id": "legacy", "status": "OBSERVED", "kind": "VISUAL_OBSERVATION",
            "source_id": "pov", "window_ms": [500, 1500], "evidence_ids": ["e-pov"], "statement": "Synthetic."}]
        with self.assertRaises(AnalysisError) as caught:
            create_packet(self.run, request, self.root)
        self.assertEqual(caught.exception.code, "HOLD_LEGACY_EVIDENCE_UNVERIFIED")
        request["claims"][0]["status"] = "UNVERIFIED"
        packet = create_packet(self.run, request, self.root)
        self.assertEqual(packet["claim_eligibility"], "UNVERIFIED_ONLY")
        self.assertEqual(packet["gaps"][-1]["code"], "LEGACY_GENERATION_IDENTITY_UNAVAILABLE")

    def test_imported_runtime_code_change_invalidates_without_project_module_copy(self):
        # The data root intentionally has no valorant_analysis package. Bind the
        # imported implementation identity without changing any real source code.
        implementation = self.prep / "synthetic-runtime.py"
        implementation.write_text("# implementation revision one\n", encoding="utf-8")
        with patch.object(runtime_implementation, "__file__", str(implementation)):
            state = start_run(self.handoff, self.root)
            self.assertEqual(check_run(state["run_path"], self.root)["status"], "PASS")
            implementation.write_text("# implementation revision two\n", encoding="utf-8")
            self.assertEqual(check_run(state["run_path"], self.root)["status"], "HOLD_RULES_CHANGED")
        self.assertFalse((self.root / "valorant_analysis").exists())

    def test_cli_harnesses_and_help_are_portable(self):
        for harness in ("generic", "codex", "antigravity", "claude-code"):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(main(["start", "--handoff", str(self.handoff), "--harness", harness], self.root), 0)
            self.assertEqual(json.loads(out.getvalue())["scope"], "paired-complete-share")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", "--run", str(self.run)], self.root), 0)


if __name__ == "__main__":
    unittest.main()
