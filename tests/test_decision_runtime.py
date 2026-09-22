"""Synthetic decision contracts only; never a gameplay-quality acceptance set."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import test_analysis_runtime as fixtures
from valorant_analysis.contracts import AnalysisError, read_json, sha256, write_json
from valorant_analysis import decision_runtime as decisions
from valorant_analysis.decision_contracts import validate_case
from valorant_analysis.decision_runtime import (case_snapshot, check_cases, evidence_page,
    get_evidence_request, record_evidence_result, request_evidence, stop_case, submit_case)
from valorant_analysis.runtime import check_run, create_packet, freeze_pov, load_run, open_replay


def case_fixture():
    """An intentionally tiny locally supported judgment, with unknown wider tactics."""
    ref = {"packet_id": "packet-pov", "evidence_id": "e-pov"}
    return {"schema_version": "valorant-decision-case.v1", "case_id": "case-1", "revision": 1,
        "previous_revision_sha256": None, "revision_reason": "Synthetic first case",
        "event_id": "event-1", "round_id": "R1", "source_id": "pov", "subject_id": "ally-01",
        "decision_ms": 1500, "interpretation_version": "synthetic-rules-model-prompt-v1",
        "exposure": {"mode": "AUDIT_ONLY_EXPOSURE_UNKNOWN", "context_id": "synthetic-context"},
        "identities": [{"identity_id": "self-pov", "participant_id": "ally-01", "source_id": "pov",
            "window_ms": [500, 2000], "status": "CONFIRMED", "evidence_refs": [ref],
            "review": {"status": "CONFIRMED", "reviewer": "synthetic human", "findings": "Synthetic identity declaration only"}}],
        "observations": [{"observation_id": "obs-1", "source_id": "pov", "subject_id": "ally-01",
            "identity_id": "self-pov", "event_id": "event-1", "round_id": "R1", "window_ms": [1000, 1001],
            "status": "OBSERVED", "kind": "LOCAL_OBSERVATION", "statement": "Synthetic visible cue at this sampled point.",
            "evidence_refs": [ref], "view_declaration": {"viewed": True, "readable": True, "reviewer": "synthetic viewer"}}],
        "information": [{"information_id": "cue-1", "observation_id": "obs-1", "channel": "VISUAL",
            "layer": "PLAYER_CHANNEL", "available_ms": [1000, 1000], "status": "AVAILABLE"}],
        "relations": [], "premises": [], "options": [],
        "judgments": [{"judgment_id": "judgment-1", "dimension": "DECISION", "kind": "LOCAL_OBSERVATION",
            "status": "OBSERVED", "strength": "SCOPED", "statement": "This sampled cue was available; broader choice is unassessed.",
            "scope": "One sampled cue; no attribution of intent or tactical quality.", "observation_ids": ["obs-1"],
            "premise_ids": [], "information_ids": ["cue-1"], "option_ids": [], "relation_ids": []}],
        "report_mapping": [{"statement_id": "sentence-1", "judgment_ids": ["judgment-1"],
            "text": "This sampled cue was available; broader choice is unassessed."}]}


class DecisionRuntimeTests(unittest.TestCase):
    # Reuse only fixture construction, without inheriting the earlier test suite.
    setUp = fixtures.AnalysisRuntimeTests.setUp
    tearDown = fixtures.AnalysisRuntimeTests.tearDown
    evidence = fixtures.AnalysisRuntimeTests.evidence
    stamp = fixtures.AnalysisRuntimeTests.stamp
    packet = fixtures.AnalysisRuntimeTests.packet
    assessment = fixtures.AnalysisRuntimeTests.assessment

    def setup_case(self, sampling="DENSE"):
        self.packet(sampling=sampling)
        return submit_case(self.run, case_fixture(), self.root)

    def evidence_request(self, **changes):
        request = {"request_id": "request-1", "case_id": "case-1", "event_id": "event-1", "source_id": "pov",
            "window_ms": [500, 1500], "modality": "VISUAL", "sampling": "DENSE",
            "question": "Verify whether the already cited sampled cue is readable.", "purpose": "VERIFY_OBSERVATION",
            "page_size": 1, "observation_ids": ["obs-1"], "explanation_ids": []}
        request.update(changes)
        return request

    def assert_hold(self, code, operation):
        with self.assertRaises(AnalysisError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)

    def test_legal_case_and_unenabled_old_state(self):
        self.assertEqual(check_cases(self.run, self.root)["status"], "NOT_ENABLED")
        self.assertNotIn("decision_runtime", load_run(self.run, self.root))
        result = self.setup_case()
        self.assertEqual(result["validation"]["judgments"]["judgment-1"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.assertEqual(check_cases(self.run, self.root)["status"], "PASS")
        self.assertEqual(result["validation"]["coaching_acceptance"], "NOT_ASSESSED")

    def test_wrong_identity_source_time_and_packet(self):
        self.packet()
        edits = [("HOLD_IDENTITY_MISMATCH", lambda c: c["observations"][0].update(subject_id="enemy-01")),
                 ("HOLD_INVALID_SOURCE", lambda c: c["observations"][0].update(source_id="missing")),
                 ("HOLD_INVALID_TIME", lambda c: c["observations"][0].update(window_ms=[1100, 1200])),
                 ("HOLD_INVALID_SOURCE", lambda c: c["observations"][0]["evidence_refs"][0].update(packet_id="fake"))]
        for code, edit in edits:
            case = copy.deepcopy(case_fixture())
            edit(case)
            self.assert_hold(code, lambda: submit_case(self.run, case, self.root))

    def test_future_information_and_replay_cannot_enter_decision(self):
        self.packet()
        case = case_fixture()
        case["decision_ms"] = 999
        self.assert_hold("HOLD_INFORMATION_LEAK", lambda: submit_case(self.run, case, self.root))
        case = case_fixture()
        case["information"][0]["available_ms"] = [1400, 1600]
        self.assert_hold("HOLD_INFORMATION_LEAK", lambda: submit_case(self.run, case, self.root))

    def test_native_enum_cannot_be_bypassed_by_false_flag(self):
        self.packet()
        case = case_fixture()
        case["judgments"][0].update(kind="STOP_SHOT", requires_native_timing=False)
        self.assert_hold("HOLD_NATIVE_EVIDENCE_REQUIRED", lambda: submit_case(self.run, case, self.root))

    def test_unknown_blocks_only_dependent_strong_judgment(self):
        self.packet()
        case = case_fixture()
        case["premises"] = [{"premise_id": "route", "name": "route_safe", "status": "UNKNOWN", "source_id": "pov",
                              "valid_window_ms": [500, 2000], "observation_ids": []}]
        judgment = copy.deepcopy(case["judgments"][0])
        judgment.update(judgment_id="blocked", kind="MISSED_SUPPORT", status="INFERRED", strength="STRONG",
                        alternative="Original task may still matter.", premise_ids=["route"])
        case["judgments"].append(judgment)
        result = submit_case(self.run, case, self.root)
        self.assertEqual(result["validation"]["judgments"]["blocked"]["status"], "BLOCKED")
        self.assertEqual(result["validation"]["judgments"]["judgment-1"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.assertEqual(result["validation"]["report_statement_count"], 1)

    def test_report_cannot_publish_blocked_or_new_text(self):
        self.packet()
        case = case_fixture()
        case["report_mapping"][0]["text"] += " Player should certainly have rotated."
        self.assert_hold("HOLD_REPORT_MAPPING", lambda: submit_case(self.run, case, self.root))
        case = case_fixture()
        case["judgments"][0]["status"] = "UNVERIFIED"
        self.assert_hold("HOLD_JUDGMENT_BLOCKED", lambda: submit_case(self.run, case, self.root))

    def test_revision_preserves_old_file_and_changes_snapshot(self):
        first = self.setup_case()
        old_hash = sha256(first["receipt"]["path"])
        before = case_snapshot(load_run(self.run, self.root))
        case = case_fixture()
        case.update(revision=2, previous_revision_sha256=old_hash, revision_reason="Narrow scope after more thought")
        case["judgments"][0]["scope"] = "Even narrower sampled point."
        second = submit_case(self.run, case, self.root)
        self.assertNotEqual(before, second["snapshot"])
        self.assertEqual(old_hash, sha256(first["receipt"]["path"]))
        self.assert_hold("HOLD_INVALID_REVISION", lambda: submit_case(self.run, case, self.root))

    def test_whole_run_freeze_and_historical_exposure_remain(self):
        self.setup_case()
        freeze_pov(self.run, self.assessment(), self.root)
        case = case_fixture()
        self.assert_hold("HOLD_POV_FROZEN", lambda: submit_case(self.run, case, self.root))
        self.assert_hold("HOLD_POV_REQUIRED", lambda: request_evidence(self.run, self.evidence_request(), self.root))
        open_replay(self.run, self.root)
        self.assertEqual(check_cases(self.run, self.root)["status"], "PASS")

    def test_single_observation_request_and_separate_view_declaration(self):
        self.setup_case()
        request_evidence(self.run, self.evidence_request(), self.root)
        result = {"result_id": "result-1", "request_id": "request-1", "status": "EXTRACTED",
            "packet_ids": ["packet-pov"], "reason": "Existing registered synthetic evidence reused",
            "tool_identity": {"name": "synthetic", "version": "1"}, "elapsed_ms": 0}
        record_evidence_result(self.run, result, self.root)
        page = evidence_page(self.run, {"request_id": "request-1"}, self.root)
        self.assertEqual(page["image_count"], 1)
        self.assertEqual(page["viewed"], "NOT_DECLARED")
        self.assertEqual(page["readability"], "NOT_DECLARED")
        self.assertEqual(page["images"][0]["actual_pts_ms"], 1200)
        record_evidence_result(self.run, {"result_id": "view-1", "request_id": "request-1", "status": "VIEW_DECLARATION",
            "page_id": page["page_id"], "viewed": True, "readable": False, "reviewer": "synthetic",
            "reason": "Opaque fixture is not a readable frame"}, self.root)
        self.assertEqual(len(get_evidence_request(self.run, "request-1", self.root)["results"]), 2)

    def test_audio_request_is_explicit_hold(self):
        self.setup_case()
        request = request_evidence(self.run, self.evidence_request(modality="AUDIO"), self.root)
        self.assertEqual(request["status"], "HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED")
        self.assert_hold("HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED", lambda: evidence_page(self.run, {"request_id": "request-1"}, self.root))

    def test_native_repeated_window_is_deduplicated_and_expansion_capped(self):
        self.setup_case()
        first = request_evidence(self.run, self.evidence_request(sampling="NATIVE", window_ms=[0, 4000]), self.root)
        second = request_evidence(self.run, self.evidence_request(request_id="renamed", sampling="NATIVE", window_ms=[1000, 5000]), self.root)
        self.assertEqual(first["native_budget"]["total_ms"], 4000)
        self.assertEqual(second["native_budget"]["total_ms"], 5000)
        third = request_evidence(self.run, self.evidence_request(request_id="same-again", sampling="NATIVE", window_ms=[0, 5000]), self.root)
        self.assertEqual(third["native_budget"]["total_ms"], 5000)

    def test_stop_keeps_unresolved_scope_without_acceptance(self):
        self.setup_case()
        stopped = stop_case(self.run, {"stop_id": "stop-1", "case_id": "case-1", "reason": "UNREADABLE",
            "explanation": "One cue supported; no wider tactical attribution", "unresolved_dependencies": ["route_safe"]}, self.root)
        self.assertEqual(stopped["coaching_acceptance"], "NOT_ASSESSED")

    def extracted(self, request_id="request-1", result_id="result-1", packet_id="packet-pov"):
        return record_evidence_result(self.run, {"result_id": result_id, "request_id": request_id,
            "status": "EXTRACTED", "packet_ids": [packet_id], "reason": "Synthetic registered evidence",
            "tool_identity": {"name": "synthetic", "version": "1"}, "elapsed_ms": 0}, self.root)

    def multi_image_case(self):
        from PIL import Image
        request, image, ledger = self.evidence()
        row = json.loads(ledger.read_text(encoding="utf-8"))
        template = row["assets"][0]
        row["assets"] = []
        for index, size in enumerate(((10, 10), (20, 10), (30, 10))):
            target = image if index == 0 else image.with_name(f"frame-{index}.png")
            Image.new("RGB", size, (index * 30, 40, 50)).save(target)
            row["assets"].append({**template, "path": target.name, "sha256": sha256(target),
                "evidence_id": "e-pov" if index == 0 else f"e-pov-{index}",
                "actual_pts_ms": 1200 + index * 100, "actual_source_ms": 1000 + index * 100,
                "actual_pts": 1200 + index * 100})
        ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
        create_packet(self.run, request, self.root)
        self.ledger = ledger
        self.packet_request = request
        return submit_case(self.run, case_fixture(), self.root)

    def change_receipt_and_all_local_hashes(self, category, index, mutate):
        """Exercise semantic checking beyond simple receipt/checkpoint hashing."""
        state = read_json(self.run)
        receipt = state["decision_runtime"][category][index]
        record = read_json(receipt["path"])
        mutate(record)
        write_json(receipt["path"], record)
        receipt["sha256"] = sha256(receipt["path"])
        previous = None
        for path in sorted((self.run.parent / "decision-runtime/journal").glob("*.json")):
            checkpoint = read_json(path)
            checkpoint["previous_sha256"] = previous
            for old in checkpoint["registry"][category]:
                if old["path"] == receipt["path"]:
                    old["sha256"] = receipt["sha256"]
            write_json(path, checkpoint)
            previous = sha256(path)
        write_json(self.run, state)

    def test_registry_deletion_and_rehashed_receipt_cannot_release_budget(self):
        self.setup_case()
        request_evidence(self.run, self.evidence_request(sampling="NATIVE", window_ms=[0, 5000]), self.root)
        original = self.run.read_bytes()
        for mutation in (lambda s: s["decision_runtime"]["requests"].clear(),
                         lambda s: s.pop("decision_runtime")):
            state = read_json(self.run)
            mutation(state)
            write_json(self.run, state)
            self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_DECISION_CHANGED")
            self.run.write_bytes(original)
        state = read_json(self.run)
        receipt = state["decision_runtime"]["requests"][0]
        altered = read_json(receipt["path"])
        altered["window_ms"] = [0, 1000]
        write_json(receipt["path"], altered)
        receipt["sha256"] = sha256(receipt["path"])
        write_json(self.run, state)
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_DECISION_CHANGED")

    def test_request_semantics_recomputed_even_after_coherent_local_rehash(self):
        self.setup_case()
        request_evidence(self.run, self.evidence_request(), self.root)
        self.change_receipt_and_all_local_hashes("requests", 0, lambda r: r.update(source_fingerprint={"size_bytes": 0}))
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_DECISION_CHANGED")

    def test_result_semantics_recomputed_even_after_coherent_local_rehash(self):
        self.setup_case()
        request_evidence(self.run, self.evidence_request(), self.root)
        self.extracted()
        self.change_receipt_and_all_local_hashes("results", 0, lambda r: r.update(status="ACCEPTED"))
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_EVIDENCE_SCOPE")

    def test_page_semantics_recomputed_even_after_coherent_local_rehash(self):
        self.multi_image_case()
        request_evidence(self.run, self.evidence_request(page_size=3), self.root)
        self.extracted()
        evidence_page(self.run, {"request_id": "request-1"}, self.root)
        self.change_receipt_and_all_local_hashes("pages", 0, lambda r: r.update(pts_range_ms=[0, 5000]))
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_DECISION_CHANGED")

    def test_page_dimensions_bytes_overlap_and_maximum_parent_id(self):
        self.multi_image_case()
        rid = "q" * 80
        request_evidence(self.run, self.evidence_request(request_id=rid, page_size=3), self.root)
        self.extracted(request_id=rid)
        first = evidence_page(self.run, {"request_id": rid, "max_pixels": 350, "overlap_previous": True}, self.root)
        self.assertEqual((first["image_count"], first["pixel_count"], first["next_cursor"]), (2, 300, 2))
        self.assertFalse(first["overlap_previous"])
        self.assertLessEqual(len(first["page_id"]), 80)
        second = evidence_page(self.run, {"request_id": rid, "cursor": 1, "snapshot_sha256": first["snapshot_sha256"],
            "max_pixels": 350, "overlap_previous": False}, self.root)
        self.assertTrue(second["overlap_previous"])
        self.assertEqual(second["overlap_frame_count"], 1)
        third = evidence_page(self.run, {"request_id": rid, "cursor": 2, "snapshot_sha256": first["snapshot_sha256"]}, self.root)
        self.assertEqual(third["image_count"], 1)
        self.assertIsNone(third["next_cursor"])
        self.assertFalse(third["overlap_previous"])
        by_bytes = evidence_page(self.run, {"request_id": rid, "max_bytes": first["images"][0]["size_bytes"]}, self.root)
        self.assertEqual(by_bytes["image_count"], 1)
        self.assertEqual(check_cases(self.run, self.root)["status"], "PASS")

    def test_historical_pages_survive_new_result_but_cursor_is_stale(self):
        self.multi_image_case()
        request_evidence(self.run, self.evidence_request(page_size=2), self.root)
        self.extracted()
        first = evidence_page(self.run, {"request_id": "request-1"}, self.root)
        folder = self.ledger.parent.with_name("extra-evidence")
        shutil.copytree(self.ledger.parent, folder)
        ledger = folder / self.ledger.name
        row = json.loads(ledger.read_text(encoding="utf-8"))
        row["assets"] = [{**row["assets"][0], "actual_source_ms": 1300, "actual_pts_ms": 1500,
                          "actual_pts": 1500, "evidence_id": "new-evidence"}]
        ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
        create_packet(self.run, {**self.packet_request, "packet_id": "extra", "ledger_paths": [str(ledger)]}, self.root)
        self.extracted(result_id="result-2", packet_id="extra")
        self.assertEqual(check_cases(self.run, self.root)["status"], "PASS")
        self.assert_hold("HOLD_PAGE_STALE", lambda: evidence_page(self.run, {"request_id": "request-1",
            "cursor": first["next_cursor"], "snapshot_sha256": first["snapshot_sha256"]}, self.root))

    def test_physical_event_keys_ignore_case_event_round_labels(self):
        self.setup_case()
        state = load_run(self.run, self.root)
        case = case_fixture()
        first = decisions._event_keys(state, case)
        case.update(case_id="renamed-case", event_id="renamed-event", round_id="renamed-round")
        self.assertEqual(first, decisions._event_keys(state, case))

    def test_cross_source_native_sum_and_run_limit(self):
        self.setup_case()
        request_evidence(self.run, self.evidence_request(sampling="NATIVE", window_ms=[0, 4000]), self.root)
        freeze_pov(self.run, self.assessment(), self.root)
        open_replay(self.run, self.root)
        self.assert_hold("HOLD_NATIVE_EVENT_BUDGET", lambda: request_evidence(self.run,
            self.evidence_request(request_id="replay-question", source_id="replay", sampling="NATIVE", window_ms=[1000, 3000]), self.root))
        items = [{"sampling": "NATIVE", "modality": "VISUAL", "window_ms": [i * 6000, i * 6000 + 5000],
                  "physical_source_key": "source", "event_identity": f"event-{i}", "event_anchor_keys": [f"anchor-{i}"]}
                 for i in range(7)]
        self.assertEqual(decisions._budget(items[:6])["total_ms"], 30000)
        self.assert_hold("HOLD_NATIVE_RUN_BUDGET", lambda: decisions._budget(items))

    def test_api_optimistic_lock_checked_inside_writer_before_receipt(self):
        self.setup_case()
        expected = sha256(self.run)
        request_evidence(self.run, self.evidence_request(), self.root, expected_run_sha256=expected)
        before = sha256(self.run)
        case = case_fixture()
        case.update(revision=2, previous_revision_sha256=load_run(self.run, self.root)["decision_runtime"]["cases"]["case-1"][-1]["sha256"])
        operations = [lambda: submit_case(self.run, case, self.root, expected_run_sha256=expected),
            lambda: request_evidence(self.run, self.evidence_request(request_id="next"), self.root, expected_run_sha256=expected),
            lambda: stop_case(self.run, {"stop_id": "stop", "case_id": "case-1", "reason": "UNREADABLE",
                "explanation": "Synthetic", "unresolved_dependencies": []}, self.root, expected_run_sha256=expected)]
        for operation in operations:
            self.assert_hold("HOLD_STALE_API_STEP", operation)
            self.assertEqual(sha256(self.run), before)

    def test_frozen_history_registration_cannot_be_removed(self):
        self.setup_case()
        freeze_pov(self.run, self.assessment(), self.root)
        state = read_json(self.run)
        state.update(pov_assessment=None, phase="POV")
        write_json(self.run, state)
        self.assertEqual(check_run(self.run, self.root)["status"], "HOLD_POV_ASSESSMENT_CHANGED")

    def test_case_report_cli_lazily_calls_renderer(self):
        import io
        import sys
        import types
        from contextlib import redirect_stdout
        from unittest.mock import Mock
        from valorant_analysis.harness_cli import main
        fake = types.ModuleType("valorant_analysis.decision_report")
        fake.write_case_report = Mock(return_value={"status": "LOCAL_REPORT_WRITTEN"})
        with patch.dict(sys.modules, {fake.__name__: fake}), redirect_stdout(io.StringIO()):
            result = main(["case-report", "--run", str(self.run), "--case-id", "case-1"], self.root)
        self.assertEqual(result, 0)
        fake.write_case_report.assert_called_once_with(str(self.run), "case-1", self.root)

    def test_api_cli_persistent_hold_state_returns_nonzero(self):
        import io
        import sys
        import types
        from contextlib import redirect_stdout
        from unittest.mock import Mock
        from valorant_analysis.harness_cli import main
        fake = types.ModuleType("valorant_analysis.decision_api")
        for held in ("HOLD_PROVIDER_RESULT", "HOLD_ACTION_INVALID", "HOLD_REQUEST_OUTCOME_UNKNOWN"):
            fake.execute_step = Mock(return_value={"state": held})
            with patch.dict(sys.modules, {fake.__name__: fake}), redirect_stdout(io.StringIO()):
                result = main(["decision-api-execute", "--run", str(self.run), "--step-id", "synthetic-step",
                               "--plan-sha256", "0" * 64], self.root)
            self.assertEqual(result, 3)
            fake.execute_step.assert_called_once()


if __name__ == "__main__":
    unittest.main()
