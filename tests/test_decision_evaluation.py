"""SYNTHETIC accounting/authorization tests; no gameplay or human quality claim."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from valorant_analysis import evaluation as e
from valorant_analysis.contracts import AnalysisError

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/decision-evaluation"


class DecisionEvaluationTests(unittest.TestCase):
    def setUp(self):
        work = ROOT / "work/vod-runs"
        work.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="evaluation-test-", dir=work)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.suite = e.read_json(EXAMPLES / "suite.synthetic.json")

    def write(self, name, value):
        path = self.base / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def freeze(self):
        path = self.base / "frozen.json"
        e.freeze(self.write("suite.json", self.suite), path)
        return path

    def package(self, frozen, plan="codex-A-static", active=None):
        path = self.base / (plan + ".json")
        e.prepare(frozen, plan, path, active)
        return path

    def result(self, package):
        p = e.read_json(package)
        result = e.read_json(EXAMPLES / "results.synthetic.template.json")
        result["package_manifest_hash"] = p["manifest_hash"]
        result["runs"][0]["input_hash"] = p["tasks"][0]["input_hash"]
        result["runs"][0]["receipt"]["host"] = p["host"]
        result["runs"][0]["receipt"]["rules_hash"] = p["rules_hash"]
        task = p["tasks"][0]["content"]
        result["runs"][0]["receipt"]["access_scope"] = task["access_scope"]
        result["runs"][0]["final_evidence_ids"] = [v["evidence_id"] for v in task["evidence"]]
        if task["condition"] == "D":
            for field in e.TACTICAL_SCORES:
                result["scores"][0].pop(field)
            result["scores"][0].update({field: True for field in e.EXPRESSION_SCORES})
            result["scores"][0]["fixed_judgment_hash"] = task["fixed_judgment_hash"]
            if "diagnosis" in result["scores"][0]:
                result["scores"][0]["diagnosis"]["evidence_ids"] = []
        result["scores"][0]["output_hash"] = e.digest(result["runs"][0]["output"])
        return result

    def do_import(self, frozen, package, result, name="import", active=None):
        path = self.base / (name + ".json")
        e.import_results(frozen, package, self.write(name + "-results.json", result), path,
                         active_import=active)
        return path

    def reported_receipt(self, result, model="SYNTHETIC-model", configuration=None):
        result["runs"][0]["receipt"].update(
            model=model, configuration={"effort": "SYNTHETIC-high"} if configuration is None else configuration,
            configuration_provenance="SYNTHETIC operator declaration",
            receipt_reference="SYNTHETIC-NO-HOST-EXECUTION",
            exposure_status="DECLARED_IN_SCOPE_FRESH_CONTEXT")
        return result

    def detailed_training(self):
        data = e.read_json(EXAMPLES / "training.synthetic.json")
        record = data["records"][0]
        record.update(observable_metrics="SYNTHETIC count of eligible decisions and conditional actions",
                      stop_condition="SYNTHETIC stop and review after one misapplication",
                      eligible_opportunities=3, successful_actions=2, misapplications=1)
        record["opportunities"] = [
            {"opportunity_id": "synthetic-opportunity-" + str(i), "source_id": "synthetic-pov",
             "window_ms": [i * 1000, i * 1000 + 500], "evidence_reference": "SYNTHETIC-NO-MEDIA",
             "observed_metrics": {"conditional_action": i < 2}, "eligible": True,
             "success": i < 2, "misapplication": i == 2}
            for i in range(3)]
        return data

    def test_complete_workflow_frozen_denominators_and_no_real_claim(self):
        f = self.freeze(); p = self.package(f)
        imported = self.do_import(f, p, self.result(p))
        report = e.evaluate(f, [imported], self.base / "report.json")
        row = next(x for x in report["summaries"] if x["plan_id"] == "codex-A-static" and x["reviewer_type"] == "human")
        self.assertEqual(row["case_count"], 2)
        self.assertEqual(row["independent_match_count"], 1)
        self.assertEqual(row["missing_runs"], ["synthetic-insufficient"])
        self.assertEqual(row["serious_error_fraction_bounds"], [0, .5])
        self.assertEqual(row["appropriate_insufficient_retention"]["denominator"], 1)
        self.assertEqual(report["coaching_certification"], "NOT_ASSESSED")
        self.assertEqual(report["training"]["status"], "NOT_ASSESSED")
        missing = next(x for x in report["summaries"] if x["plan_id"] == "api-D-static")
        self.assertEqual(missing["status"], "NOT_RUN")

    def test_corrections_reject_outside_source_window_modality_cutoff(self):
        for field, value in [("source_id", "replay"), ("window_ms", [1000, 1500]), ("modality", "audio"), ("available_at_ms", 1001)]:
            suite = copy.deepcopy(self.suite)
            suite["cases"][0]["evidence"][0][field] = value
            with self.subTest(field=field), self.assertRaises(AnalysisError):
                e.validate_suite(suite)

    def test_corrections_cannot_use_later_acquired_evidence(self):
        self.suite["cases"][0]["corrections"]["B"][0]["evidence_ids"] = ["additional"]
        with self.assertRaises(AnalysisError):
            self.freeze()

    def test_blind_requires_explicit_seal_before_freeze_and_prepare(self):
        self.suite["role"] = "blind"
        with self.assertRaises(AnalysisError):
            self.freeze()
        with self.assertRaises(AnalysisError):
            e.prepare(self.write("raw.json", self.suite), "codex-A-static", self.base / "bad.json")

    def test_hash_tampering_fails(self):
        f = self.freeze()
        record = e.read_json(f); record["suite"]["rules"]["task"] = "changed"
        self.write("frozen.json", record)
        with self.assertRaises(AnalysisError):
            self.package(f)

    def test_host_neutral_payload_and_condition_isolation(self):
        f = self.freeze()
        codex = e.read_json(self.package(f))
        other = e.read_json(self.package(f, "antigravity-A-static"))
        self.assertEqual(codex["tasks"], other["tasks"])
        for condition, count in [("A", 0), ("B", 1), ("C", 2), ("D", 0)]:
            path = self.base / ("condition-" + condition + ".json")
            package = e.prepare(f, "codex-" + condition + "-static", path)
            task = package["tasks"][0]["content"]
            self.assertEqual(len(task["corrections"]), count)
            self.assertEqual(task["fixed_judgment"] is not None, condition == "D")
            self.assertNotIn("EXTRA_INFORMATION_EXCLUDED", json.dumps(package))
            self.assertNotIn("assessability", task)

    def test_static_rejects_additional_evidence_and_self_review(self):
        f = self.freeze(); p = self.package(f)
        result = self.result(p)
        result["runs"][0]["final_evidence_ids"].append("additional")
        with self.assertRaises(AnalysisError):
            self.do_import(f, p, result)
        result = self.result(p)
        result["scores"][0]["reviewer_id"] = result["runs"][0]["author_id"]
        with self.assertRaises(AnalysisError):
            self.do_import(f, p, result)

    def test_model_review_stays_separate_and_target_is_not_actual(self):
        self.suite["plans"][0]["target_model"] = "declared-premium-model"
        f = self.freeze(); p = self.package(f); result = self.result(p)
        result["scores"][0]["reviewer_type"] = "model"
        imported = self.do_import(f, p, result)
        record = e.read_json(imported)
        self.assertEqual(record["runs"]["synthetic-decision"]["configuration_status"], "CONFIG_UNVERIFIED")
        report = e.evaluate(f, [imported], self.base / "report.json")
        human = next(x for x in report["summaries"] if x["plan_id"] == "codex-A-static" and x["reviewer_type"] == "human")
        self.assertEqual(human["status"], "NOT_ASSESSED")

    def test_active_final_control_requires_complete_actual_active_run(self):
        f = self.freeze()
        with self.assertRaises(AnalysisError):
            self.package(f, "codex-A-final")
        p = self.package(f, "codex-A-active"); result = self.result(p)
        result["runs"][0]["final_evidence_ids"].append("additional")
        second = copy.deepcopy(result["runs"][0]); second["case_id"] = "synthetic-insufficient"
        second["input_hash"] = e.read_json(p)["tasks"][1]["input_hash"]
        result["runs"].append(second)
        imported = self.do_import(f, p, result)
        final = e.read_json(self.package(f, "codex-A-final", imported))
        self.assertEqual({v["evidence_id"] for v in final["tasks"][0]["content"]["evidence"]}, {"initial", "additional"})
        self.assertEqual(final["active_import_hash"], e.read_json(imported)["manifest_hash"])

    def test_comparison_rejects_actual_capability_mismatch(self):
        f = self.freeze(); p1 = self.package(f); p2 = self.package(f, "antigravity-A-static")
        r1, r2 = self.result(p1), self.result(p2)
        for r in (r1, r2):
            r["runs"][0]["receipt"].update(model="reported-model", configuration_provenance="local receipt", receipt_reference="synthetic-receipt", exposure_status="DECLARED_IN_SCOPE_FRESH_CONTEXT")
        r2["runs"][0]["receipt"]["capability_scope"] = {"modalities": ["text", "audio"]}
        i1 = self.do_import(f, p1, r1, "one"); i2 = self.do_import(f, p2, r2, "two")
        report = e.evaluate(f, [i1, i2], self.base / "report.json")
        self.assertIn("ACTUAL_CAPABILITY_SCOPE_MISMATCH", report["comparisons"][0]["reasons"])

    def test_training_uses_opportunities_and_stays_unassessed(self):
        f = self.freeze(); path = self.base / "training.json"
        e.import_training(f, EXAMPLES / "training.synthetic.json", path)
        report = e.evaluate(f, [], self.base / "report.json", training_paths=[path])
        self.assertEqual(report["training"]["rows"][0]["success"]["denominator"], 3)
        self.assertEqual(report["training"]["causal_training_effect"], "NOT_ASSESSED")
        with self.assertRaises(AnalysisError):
            e.evaluate(f, [], self.base / "duplicate.json", training_paths=[path, path])

    def test_output_boundary_and_immutable_artifacts(self):
        f = self.freeze()
        with self.assertRaises(AnalysisError):
            e.prepare(f, "codex-A-static", ROOT / "forbidden-evaluation.json")
        p = self.package(f)
        with self.assertRaises(AnalysisError):
            e.prepare(f, "codex-A-static", p)

    def test_media_scope_binds_explicit_stream_without_opening_media(self):
        case = self.suite["cases"][0]
        case["access_scope"][0]["modalities"] = ["audio"]
        for item in case["evidence"]:
            item["modality"] = "audio"
            item["stream_index"] = 2
        with self.assertRaises(AnalysisError):
            e.validate_suite(self.suite)
        case["access_scope"][0]["stream_index"] = 2
        e.validate_suite(self.suite)
        case["evidence"][0]["stream_index"] = 1
        with self.assertRaises(AnalysisError):
            e.validate_suite(self.suite)

    def test_a_only_suite_does_not_require_invented_human_judgment(self):
        self.suite["plans"] = [p for p in self.suite["plans"] if p["condition"] == "A"]
        for case in self.suite["cases"]:
            case.pop("fixed_judgment")
            case.pop("corrections")
        f = self.freeze()
        task = e.read_json(self.package(f))["tasks"][0]["content"]
        self.assertIsNone(task["fixed_judgment"])
        self.assertEqual(task["corrections"], [])

    def test_d_has_only_fixed_judgment_and_expression_scores(self):
        f = self.freeze(); p = self.package(f, "codex-D-static")
        task = e.read_json(p)["tasks"][0]["content"]
        self.assertEqual(task["evidence"], [])
        self.assertEqual(task["sources"], [])
        self.assertEqual(task["access_scope"], [])
        self.assertNotIn("requestable_evidence", task)
        self.assertEqual(task["fixed_judgment_hash"], e.digest(task["fixed_judgment"]))
        result = self.result(p)
        imported = self.do_import(f, p, result)
        report = e.evaluate(f, [imported], self.base / "report.json")
        row = next(r for r in report["summaries"] if r["plan_id"] == "codex-D-static" and r["reviewer_type"] == "human")
        self.assertEqual(row["expression_metrics"]["judgment_fidelity"]["denominator"], 2)
        self.assertEqual(row["expression_metrics"]["judgment_fidelity"]["numerator"], 1)
        self.assertNotIn("valid_judgeable_coverage", row)
        self.assertNotIn("feasible_recommendations", row)
        result["scores"][0]["fixed_judgment_hash"] = "wrong-judgment"
        with self.assertRaises(AnalysisError):
            self.do_import(f, p, result, "wrong-judgment")
        result = self.result(p)
        result["scores"][0]["judgment_fidelity"] = "SYNTHETIC-untyped-score"
        with self.assertRaises(AnalysisError):
            self.do_import(f, p, result, "untyped-expression")
        result = self.result(p)
        result["runs"][0]["final_evidence_ids"] = ["initial"]
        with self.assertRaises(AnalysisError):
            self.do_import(f, p, result, "raw-evidence-in-D")

    def test_d_rejects_active_evidence_acquisition(self):
        plan = next(p for p in self.suite["plans"] if p["plan_id"] == "codex-D-static")
        plan["mode"] = "active"
        with self.assertRaises(AnalysisError):
            e.validate_suite(self.suite)

    def test_partial_active_control_retains_denominator_and_blocks_invented_completion(self):
        f = self.freeze(); p = self.package(f, "codex-A-active")
        result = self.result(p)
        result["runs"][0]["final_evidence_ids"].append("additional")
        active = self.do_import(f, p, result, "active")
        control = self.package(f, "codex-A-final", active)
        tasks = e.read_json(control)["tasks"]
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[1]["status"], "NOT_RUN")
        self.assertEqual(tasks[1]["content"]["reason"], "ACTIVE_CASE_NOT_COMPLETED")
        final_result = self.result(control)
        final = self.do_import(f, control, final_result, "control", active)
        report = e.evaluate(f, [active, final], self.base / "report.json")
        row = next(r for r in report["summaries"] if r["plan_id"] == "codex-A-final" and r["reviewer_type"] == "human")
        self.assertEqual(row["case_count"], 2)
        self.assertEqual(row["missing_runs"], ["synthetic-insufficient"])
        fake = copy.deepcopy(final_result["runs"][0])
        fake.update(case_id="synthetic-insufficient", input_hash=tasks[1]["input_hash"])
        final_result["runs"].append(fake)
        with self.assertRaises(AnalysisError):
            self.do_import(f, control, final_result, "invented-control", active)

    def test_same_final_import_rechecks_exact_origin_and_evidence(self):
        f = self.freeze(); p = self.package(f, "codex-A-active")
        result = self.result(p)
        result["runs"][0]["final_evidence_ids"].append("additional")
        active = self.do_import(f, p, result, "active")
        control = self.package(f, "codex-A-final", active)
        with self.assertRaises(AnalysisError):
            self.do_import(f, control, self.result(control), "no-origin")
        altered = e.read_json(control)
        altered["tasks"][0]["content"]["evidence"] = altered["tasks"][0]["content"]["evidence"][:1]
        altered["tasks"][0]["input_hash"] = e.digest(altered["tasks"][0]["content"])
        altered.pop("manifest_hash")
        altered_path = self.write("resealed-package.json", e.seal(altered))
        with self.assertRaises(AnalysisError):
            self.do_import(f, altered_path, self.result(altered_path), "changed-final-set", active)
        result["runs"][0]["author_id"] = "SYNTHETIC-another-run"
        second_active = self.do_import(f, p, result, "second-active")
        with self.assertRaises(AnalysisError):
            self.do_import(f, control, self.result(control), "wrong-origin", second_active)
        final = self.do_import(f, control, self.result(control), "valid-control", active)
        report = e.evaluate(f, [second_active, final], self.base / "report.json")
        self.assertIn("CONTROL_ACTIVE_LINEAGE_MISMATCH", report["comparisons"][0]["reasons"])

    def test_empty_configuration_and_target_labels_never_verify_configuration(self):
        self.suite["plans"][0].update(target_model="SYNTHETIC-requested", target_configuration={"effort": "SYNTHETIC-high"})
        f = self.freeze(); p = self.package(f)
        result = self.reported_receipt(self.result(p), model="SYNTHETIC-actual", configuration={})
        imported = self.do_import(f, p, result)
        run = e.read_json(imported)["runs"]["synthetic-decision"]
        self.assertEqual(run["configuration_status"], "CONFIG_UNVERIFIED")
        self.assertEqual(run["configuration_verification"], "CONFIG_UNVERIFIED")
        self.assertEqual(run["target_match_status"], "CONFIG_MISMATCH_REPORTED")
        report = e.evaluate(f, [imported], self.base / "report.json")
        receipt = report["run_receipts"]["codex-A-static"]
        self.assertEqual(receipt["target_model"], "SYNTHETIC-requested")
        self.assertEqual(receipt["cases"]["synthetic-decision"]["receipt"]["model"], "SYNTHETIC-actual")
        result = self.reported_receipt(self.result(p), model="SYNTHETIC-requested")
        matching = self.do_import(f, p, result, "matching-declaration")
        run = e.read_json(matching)["runs"]["synthetic-decision"]
        self.assertEqual(run["configuration_status"], "RECEIPT_REPORTED_NOT_INDEPENDENTLY_VERIFIED")
        self.assertEqual(run["configuration_verification"], "CONFIG_UNVERIFIED")
        self.assertEqual(run["target_match_status"], "MATCH_REPORTED_NOT_VERIFIED")

    def test_acquisition_comparison_separates_model_and_effort_changes(self):
        f = self.freeze(); static = self.package(f); active = self.package(f, "codex-A-active")
        i1 = self.do_import(f, static, self.reported_receipt(self.result(static)), "static")
        for name, model, configuration, reason in [
            ("model", "SYNTHETIC-other", {"effort": "SYNTHETIC-high"}, "ACQUISITION_ACTUAL_MODEL_MISMATCH"),
            ("effort", "SYNTHETIC-model", {"effort": "SYNTHETIC-low"}, "ACQUISITION_ACTUAL_CONFIGURATION_MISMATCH")]:
            with self.subTest(change=name):
                i2 = self.do_import(f, active, self.reported_receipt(self.result(active), model, configuration), name)
                report = e.evaluate(f, [i1, i2], self.base / (name + "-report.json"))
                comparison = report["comparisons"][0]
                self.assertEqual(comparison["status"], "NOT_COMPARABLE")
                self.assertIn(reason, comparison["reasons"])
                self.assertNotIn("FINAL_EVIDENCE_MISMATCH", comparison["reasons"])
                self.assertEqual(comparison["configuration_verification"], "CONFIG_UNVERIFIED")

    def test_completed_unscored_case_stays_missing_score_not_zero_error(self):
        f = self.freeze(); p = self.package(f); result = self.result(p)
        result["scores"] = []
        imported = self.do_import(f, p, result)
        report = e.evaluate(f, [imported], self.base / "report.json")
        row = next(r for r in report["summaries"] if r["plan_id"] == "codex-A-static" and r["reviewer_type"] == "human")
        self.assertEqual(row["status"], "NOT_ASSESSED")
        self.assertEqual(row["serious_error_fraction_bounds"], [0, 1])
        self.assertEqual(set(row["missing_scores"]), {"synthetic-decision", "synthetic-insufficient"})
        self.assertEqual(row["valid_judgeable_coverage"]["denominator"], 1)
        self.assertEqual(row["valid_judgeable_coverage"]["numerator"], 0)

    def test_diagnosis_preserves_error_layer_and_rejects_undelivered_evidence(self):
        f = self.freeze(); p = self.package(f); result = self.result(p)
        result["scores"][0]["diagnosis"] = {"earliest_error_layer": "TOOL_EVIDENCE",
            "rationale": "SYNTHETIC wrong tool association example", "evidence_ids": ["initial"]}
        imported = self.do_import(f, p, result)
        report = e.evaluate(f, [imported], self.base / "report.json")
        row = next(r for r in report["summaries"] if r["plan_id"] == "codex-A-static" and r["reviewer_type"] == "human")
        self.assertEqual(row["diagnostic_layers"]["TOOL_EVIDENCE"], 1)
        self.assertEqual(row["missing_diagnoses"], ["synthetic-insufficient"])
        result["scores"][0]["diagnosis"]["evidence_ids"] = ["additional"]
        with self.assertRaises(AnalysisError):
            self.do_import(f, p, result, "unseen-diagnosis")

    def test_training_detail_preserves_unknowns_and_stop_condition(self):
        f = self.freeze(); data = self.detailed_training(); record = data["records"][0]
        record["opportunities"][1].update(success="UNKNOWN", misapplication="UNKNOWN")
        record["successful_actions"] = 1
        unknown = copy.deepcopy(record["opportunities"][1])
        unknown.update(opportunity_id="synthetic-unreviewed", eligible="UNKNOWN")
        record["opportunities"].append(unknown)
        imported = self.base / "training.json"
        e.import_training(f, self.write("training-input.json", data), imported)
        report = e.evaluate(f, [], self.base / "report.json", training_paths=[imported])
        row = report["training"]["rows"][0]
        self.assertEqual(row["success"]["denominator"], 3)
        self.assertEqual(row["missingness"], {"candidate_opportunities": 4, "unknown_eligibility": 1,
                                            "unknown_success": 1, "unknown_misapplication": 1})
        self.assertEqual(row["success_fraction_bounds"], [1 / 3, 2 / 3])
        self.assertEqual(row["misapplication_fraction_bounds"], [1 / 3, 2 / 3])
        self.assertEqual(row["stop_condition"], record["stop_condition"])
        self.assertEqual(report["training"]["status"], "NOT_ASSESSED")
        self.assertEqual(report["training"]["causal_training_effect"], "NOT_ASSESSED")
        record["successful_actions"] = 2
        with self.assertRaises(AnalysisError):
            e.import_training(f, self.write("wrong-aggregate.json", data), self.base / "wrong-training.json")

    def test_training_rejects_reused_opportunity_across_periods_and_imports(self):
        f = self.freeze(); data = self.detailed_training()
        original = data["records"][0]
        reused = copy.deepcopy(original)
        reused.update(record_id="synthetic-before", period="before")
        data["records"].append(reused)
        with self.assertRaises(AnalysisError):
            e.import_training(f, self.write("reused-one-file.json", data), self.base / "invalid-training.json")
        imports = []
        for i, record in enumerate((original, reused)):
            output = self.base / ("training-" + str(i) + ".json")
            e.import_training(f, self.write("training-input-" + str(i) + ".json", {"records": [record]}), output)
            imports.append(output)
        with self.assertRaises(AnalysisError):
            e.evaluate(f, [], self.base / "reused-report.json", training_paths=imports)


if __name__ == "__main__":
    unittest.main()
