"""Public SYNTHETIC contract counterexamples; no media or coaching-quality gold."""
from __future__ import annotations

import copy
import hashlib
import unittest

from test_decision_runtime import case_fixture
from valorant_analysis.contracts import AnalysisError
from valorant_analysis.decision_contracts import validate_case


def review():
    return {"status": "CONFIRMED", "reviewer": "SYNTHETIC fixture",
            "findings": "Mechanical declaration only; no source media was viewed."}


class DecisionContractTests(unittest.TestCase):
    def setUp(self):
        self.case = case_fixture()
        self.case["identities"][0]["window_ms"] = [0, 5000]
        self.state = {"phase": "POV", "sources": [
            {"source_id": "pov", "role": "pov", "duration_ms": 5000},
            {"source_id": "replay", "role": "replay", "duration_ms": 5000}]}
        self.participants = {"ally-01", "enemy-01"}
        self.packets = {"packet-pov": {"source_id": "pov", "window_ms": [0, 5000],
            "images": [self.image("e-pov", 1000)]}}

    @staticmethod
    def image(eid, ms, sampling="DENSE"):
        return {"evidence_id": eid, "actual_source_ms": ms, "sampling": sampling,
                "sha256": hashlib.sha256(eid.encode()).hexdigest()}

    def check(self):
        return validate_case(self.case, self.state, self.packets, self.participants)

    def assert_hold(self, code):
        with self.assertRaises(AnalysisError) as caught:
            self.check()
        self.assertEqual(code, caught.exception.code)

    def add_observation(self, oid, source, ms, *, subject="ally-01", sampling="DENSE"):
        packet_id, eid = "packet-" + source, "e-" + oid
        packet = self.packets.setdefault(packet_id, {"source_id": source, "window_ms": [0, 5000], "images": []})
        packet["images"].append(self.image(eid, ms, sampling))
        ref = {"packet_id": packet_id, "evidence_id": eid}
        identity_id = "id-" + source + "-" + subject
        if not any(i["identity_id"] == identity_id for i in self.case["identities"]):
            self.case["identities"].append({"identity_id": identity_id, "participant_id": subject,
                "source_id": source, "window_ms": [0, 5000], "status": "CONFIRMED",
                "evidence_refs": [ref], "review": review()})
        observation = copy.deepcopy(self.case["observations"][0])
        observation.update(observation_id=oid, source_id=source, subject_id=subject,
                           identity_id=identity_id, window_ms=[ms, ms + 1], evidence_refs=[ref])
        self.case["observations"].append(observation)
        return observation

    def paired(self):
        self.add_observation("pov-anchor-2", "pov", 1200)
        self.add_observation("replay-anchor-1", "replay", 2000)
        self.add_observation("replay-anchor-2", "replay", 2200)
        relation = {"relation_id": "pair-1", "status": "CONFIRMED", "conflicts": [],
            "event_review": review(), "segments": [{"segment_id": "segment-1", "left_source_id": "pov",
                "right_source_id": "replay", "left_window_ms": [500, 2000], "right_window_ms": [1500, 3000],
                "error_ms": 0, "discontinuity": False, "mapping_kind": "LINEAR_WITHIN_SEGMENT", "review": review()}],
            "anchors": [
                {"anchor_id": "anchor-1", "segment_id": "segment-1", "left_observation_id": "obs-1",
                 "right_observation_id": "replay-anchor-1", "kind": "ROUND_SCORE", "review": review()},
                {"anchor_id": "anchor-2", "segment_id": "segment-1", "left_observation_id": "pov-anchor-2",
                 "right_observation_id": "replay-anchor-2", "kind": "UTILITY", "review": review()}],
            "observation_links": [self.link("obs-1", "replay-anchor-1")]}
        self.case["relations"] = [relation]
        judgment = copy.deepcopy(self.case["judgments"][0])
        judgment.update(judgment_id="paired", dimension="OUTCOME", information_ids=[],
                        observation_ids=["obs-1", "replay-anchor-1"], relation_ids=["pair-1"])
        self.case["judgments"].append(judgment)
        return relation, judgment

    @staticmethod
    def link(left, right, lid="link-1", relationship="SAME_SUBJECT_EVENT"):
        return {"link_id": lid, "segment_id": "segment-1", "left_observation_id": left,
                "right_observation_id": right, "relationship": relationship, "review": review()}

    def premise(self, pid, name=None, *, status="KNOWN", observation_ids=None, **extra):
        premise = {"premise_id": pid, "name": name or pid, "status": status, "value": "SYNTHETIC declared value",
                   "source_id": "pov", "valid_window_ms": [0, 5000],
                   "observation_ids": ["obs-1"] if observation_ids is None else observation_ids, **extra}
        self.case["premises"].append(premise)
        return premise

    def timed_option(self):
        quantities = {"information_ms": [1000, 1000], "preparation_ms": [100, 200],
                      "travel_or_effect_ms": [300, 500], "opportunity_end_ms": [1900, 2000]}
        for key, span in quantities.items():
            self.premise(key, interval_ms=span)
        option = {"option_id": "option-1", "action": "SYNTHETIC alternate route", "premise_ids": [],
                  "feasibility": "TIME_POSSIBLE", "conditions": "Synthetic interval arithmetic only",
                  "timing": {"source_id": "pov", **quantities, "slack_ms": [200, 600],
                             "premise_ids": list(quantities), "opportunity_definition": "Synthetic effect deadline"}}
        self.case["options"] = [option]
        return option

    def test_existing_single_source_interface_is_compatible(self):
        checked = self.check()
        self.assertEqual(checked["judgments"]["judgment-1"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.assertEqual(checked["coaching_acceptance"], "NOT_ASSESSED")

    def test_available_information_cannot_hide_later_sample_behind_earlier_one(self):
        self.packets["packet-pov"]["images"].append(self.image("later", 1400))
        self.case["observations"][0]["evidence_refs"].append({"packet_id": "packet-pov", "evidence_id": "later"})
        self.case["observations"][0]["window_ms"] = [1000, 1401]
        self.assert_hold("HOLD_INFORMATION_LEAK")

    def test_confirmed_mapping_does_not_claim_semantic_acceptance(self):
        self.paired()
        checked = self.check()
        self.assertEqual(checked["judgments"]["paired"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.assertEqual(checked["semantic_validation"], "REQUIRES_CONTENT_REVIEW")

    def test_range_coverage_cannot_substitute_for_exact_observation_link(self):
        _, judgment = self.paired()
        self.add_observation("actual-pov", "pov", 1100)
        self.add_observation("actual-replay", "replay", 2100)
        judgment["observation_ids"] = ["actual-pov", "actual-replay"]
        self.assert_hold("HOLD_RELATION_REQUIRED")

    def test_exact_event_links_can_compare_different_identified_subjects(self):
        relation, judgment = self.paired()
        self.add_observation("actual-pov", "pov", 1100)
        self.add_observation("actual-replay", "replay", 2100, subject="enemy-01")
        relation["observation_links"] = [self.link("actual-pov", "actual-replay", relationship="SAME_EVENT")]
        judgment["observation_ids"] = ["actual-pov", "actual-replay"]
        self.assertEqual(self.check()["judgments"]["paired"]["status"], "SUPPORTED_WITHIN_SCOPE")
        relation["observation_links"][0]["relationship"] = "SAME_SUBJECT_EVENT"
        self.assert_hold("HOLD_IDENTITY_MISMATCH")

    def test_exact_link_still_requires_matching_event_and_segment(self):
        relation, _ = self.paired()
        relation["observation_links"][0]["segment_id"] = "absent"
        self.assert_hold("HOLD_DANGLING_REFERENCE")
        relation["observation_links"][0]["segment_id"] = "segment-1"
        self.case["observations"][2]["event_id"] = "different-event"
        self.assert_hold("HOLD_EVENT_MISMATCH")

    def test_renamed_anchor_cannot_reuse_even_part_of_evidence(self):
        relation, _ = self.paired()
        original = copy.deepcopy(self.case["observations"][0])
        original["observation_id"] = "renamed-plus-extra"
        self.packets["packet-pov"]["images"].append(self.image("extra", 1000))
        original["evidence_refs"].append({"packet_id": "packet-pov", "evidence_id": "extra"})
        self.case["observations"].append(original)
        relation["anchors"].append({**relation["anchors"][0], "anchor_id": "renamed-anchor",
                                    "left_observation_id": "renamed-plus-extra", "kind": "OBJECTIVE"})
        self.assert_hold("HOLD_DUPLICATE_ANCHOR")

    def test_two_anchor_labels_do_not_establish_independent_kinds(self):
        relation, _ = self.paired()
        relation["anchors"][1]["kind"] = "ROUND_SCORE"
        self.assert_hold("HOLD_WEAK_ANCHOR")

    def test_segment_overlap_on_either_clock_is_rejected(self):
        relation, _ = self.paired()
        relation["segments"].append({**relation["segments"][0], "segment_id": "second",
                                     "left_window_ms": [2000, 2500], "right_window_ms": [2500, 3500]})
        self.assert_hold("HOLD_RELATION_OVERLAP")

    def test_segment_mapping_and_review_are_separate_from_event_review(self):
        relation, _ = self.paired()
        del relation["segments"][0]["review"]
        self.assert_hold("HOLD_SEMANTIC_REVIEW_REQUIRED")

    def test_known_conflicts_and_discontinuities_cannot_be_confirmed(self):
        relation, _ = self.paired()
        relation["conflicts"] = ["Synthetic score disagreement"]
        self.assert_hold("HOLD_RELATION_CONFLICT")
        relation["conflicts"] = []
        relation["segments"][0]["discontinuity"] = True
        self.assert_hold("HOLD_DISCONTINUITY")

    def test_uncertain_identity_cannot_be_promoted_by_event_review(self):
        self.paired()
        obs = self.case["observations"][2]
        obs["status"] = "INFERRED"
        next(i for i in self.case["identities"] if i["identity_id"] == obs["identity_id"])["status"] = "INFERRED"
        self.assert_hold("HOLD_IDENTITY_UNVERIFIED")

    def test_nested_unknown_blocks_only_dependent_judgment(self):
        self.premise("unknown-route", status="UNKNOWN", observation_ids=[])
        self.premise("apparently-known", premise_ids=["unknown-route"])
        dependent = copy.deepcopy(self.case["judgments"][0])
        dependent.update(judgment_id="dependent", premise_ids=["apparently-known"])
        self.case["judgments"].append(dependent)
        checked = self.check()["judgments"]
        self.assertEqual(checked["judgment-1"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.assertIn("UNKNOWN_OR_CONFLICTED_PREMISE", checked["dependent"]["blocked_by"])

    def test_recursive_premise_cycle_is_not_silently_ignored(self):
        self.premise("one", premise_ids=["two"])
        self.premise("two", premise_ids=["one"])
        self.assert_hold("HOLD_DEPENDENCY_CYCLE")

    def test_timing_only_future_dependency_cannot_escape_decision_cutoff(self):
        self.timed_option()
        future = self.add_observation("future", "pov", 1800)
        self.case["premises"][1]["observation_ids"] = [future["observation_id"]]
        self.case["judgments"][0]["option_ids"] = ["option-1"]
        self.assert_hold("HOLD_INFORMATION_LEAK")

    def test_option_information_quantity_must_match_available_channel_interval(self):
        option = self.timed_option()
        self.case["judgments"][0]["option_ids"] = ["option-1"]
        option["timing"]["information_ms"] = [1100, 1100]
        option["timing"]["slack_ms"] = [100, 500]
        self.case["premises"][0]["interval_ms"] = [1100, 1100]
        self.assert_hold("HOLD_INFORMATION_LEAK")

    def test_unknown_timing_is_local_to_its_dependent_judgment(self):
        self.timed_option()
        self.case["premises"][1]["status"] = "UNKNOWN"
        dependent = copy.deepcopy(self.case["judgments"][0])
        dependent.update(judgment_id="dependent", option_ids=["option-1"])
        self.case["judgments"].append(dependent)
        checked = self.check()["judgments"]
        self.assertEqual(checked["judgment-1"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.assertEqual(checked["dependent"]["status"], "BLOCKED")

    def test_strong_support_needs_release_route_resources_and_arrival_bounds(self):
        self.timed_option()
        names = ["information_available", "original_task_releasable", "route_safe", "resources_available",
                 "opportunity_window", "arrival_time"]
        for name in names:
            self.premise(name, interval_ms=[1400, 1700] if name == "arrival_time" else None)
        judgment = copy.deepcopy(self.case["judgments"][0])
        judgment.update(judgment_id="support", kind="MISSED_SUPPORT", status="INFERRED", strength="STRONG",
                        alternative="SYNTHETIC original task might still matter", premise_ids=names, option_ids=["option-1"])
        self.case["judgments"].append(judgment)
        self.assertEqual(self.check()["judgments"]["support"]["status"], "SUPPORTED_WITHIN_SCOPE")
        next(p for p in self.case["premises"] if p["name"] == "arrival_time")["interval_ms"] = [1000, 1001]
        self.assertIn("SUPPORTED_SUPPORT_ARRIVAL_REQUIRED", self.check()["judgments"]["support"]["blocked_by"])
        judgment["premise_ids"].remove("original_task_releasable")
        self.assertIn("MISSING_CRITICAL_PREMISE", self.check()["judgments"]["support"]["blocked_by"])

    def test_cross_source_premise_requires_exact_link_even_when_direct_support_is_pov(self):
        _, judgment = self.paired()
        unlinked = self.add_observation("unlinked-replay", "replay", 2400)
        self.premise("replay-context", source_id="replay", observation_ids=[unlinked["observation_id"]])
        judgment["observation_ids"] = ["obs-1"]
        judgment["premise_ids"] = ["replay-context"]
        self.assert_hold("HOLD_RELATION_REQUIRED")

    def test_order_field_cannot_be_smuggled_under_local_observation_kind(self):
        self.add_observation("second", "pov", 1200)
        judgment = self.case["judgments"][0]
        judgment.update(observation_ids=["obs-1", "second"], requires_native_timing=False,
                        order={"before_observation_id": "obs-1", "after_observation_id": "second"})
        self.assert_hold("HOLD_NATIVE_EVIDENCE_REQUIRED")

    def test_native_flag_cannot_replace_sampling_and_one_frame_is_insufficient(self):
        self.case["judgments"][0].update(kind="STOP_SHOT", requires_native_timing=False)
        self.assert_hold("HOLD_NATIVE_EVIDENCE_REQUIRED")
        self.packets["packet-pov"]["images"][0]["sampling"] = "NATIVE"
        self.assert_hold("HOLD_NATIVE_EVIDENCE_REQUIRED")
        self.case['judgments'][0]['kind'] = 'LOCAL_OBSERVATION'
        self.case['observations'][0]['kind'] = 'STOP_SHOT'
        self.assert_hold('HOLD_NATIVE_EVIDENCE_REQUIRED')

    def test_native_order_uses_uncertainty_and_supports_reverse_clock_direction(self):
        relation, judgment = self.paired()
        self.add_observation("later-pov", "pov", 1300, sampling="NATIVE")
        for packet in self.packets.values():
            for image in packet["images"]:
                image["sampling"] = "NATIVE"
        relation["observation_links"] = [self.link("later-pov", "replay-anchor-1")]
        judgment.update(kind="TEMPORAL_ORDER", observation_ids=["replay-anchor-1", "later-pov"],
                        order={"before_observation_id": "replay-anchor-1", "after_observation_id": "later-pov"})
        self.assertEqual(self.check()["judgments"]["paired"]["status"], "SUPPORTED_WITHIN_SCOPE")
        relation["segments"][0]["error_ms"] = 300
        self.assert_hold("HOLD_UNCERTAIN_ORDER")

    def test_order_cannot_cherry_pick_the_favorable_confirmed_mapping(self):
        relation, judgment = self.paired()
        self.add_observation("later-pov", "pov", 1300, sampling="NATIVE")
        for packet in self.packets.values():
            for image in packet["images"]:
                image["sampling"] = "NATIVE"
        relation["observation_links"] = [self.link("later-pov", "replay-anchor-1")]
        judgment.update(kind="TEMPORAL_ORDER", observation_ids=["replay-anchor-1", "later-pov"],
                        order={"before_observation_id": "replay-anchor-1", "after_observation_id": "later-pov"})
        uncertain = copy.deepcopy(relation)
        uncertain["relation_id"] = "pair-uncertain"
        uncertain["segments"][0]["error_ms"] = 300
        self.case["relations"].append(uncertain)
        judgment["relation_ids"].append("pair-uncertain")
        self.assert_hold("HOLD_UNCERTAIN_ORDER")

    def test_inferred_premise_support_cannot_be_laundered_into_observed_judgment(self):
        inferred = self.add_observation("inferred", "pov", 1200)
        inferred["status"] = "INFERRED"
        self.premise("apparently-known", observation_ids=["inferred"])
        self.case["judgments"][0]["premise_ids"] = ["apparently-known"]
        self.case["report_mapping"] = []
        self.assertIn("INFERRED_SUPPORT_CANNOT_BECOME_OBSERVED", self.check()["judgments"]["judgment-1"]["blocked_by"])

    def test_inferred_observation_and_outcome_cannot_become_observed_decision_quality(self):
        self.case["report_mapping"] = []
        self.case["observations"][0]["status"] = "INFERRED"
        checked = self.check()["judgments"]["judgment-1"]
        self.assertIn("INFERRED_SUPPORT_CANNOT_BECOME_OBSERVED", checked["blocked_by"])
        self.case["observations"][0].update(status="OBSERVED", kind="OUTCOME")
        self.assertIn("OUTCOME_DOES_NOT_ESTABLISH_DECISION_QUALITY", self.check()["judgments"]["judgment-1"]["blocked_by"])

    def test_conditional_unknown_must_stay_adjacent_in_exact_report_mapping(self):
        self.premise("unknown", status="UNKNOWN", observation_ids=[])
        judgment = self.case["judgments"][0]
        judgment.update(status="INFERRED", strength="CONDITIONAL", premise_ids=["unknown"],
                        conditional_premise_ids=["unknown"], conditions="Only if the route is clear",
                        alternative="Original task may still matter", statement="Only if the route is clear: test this route.")
        self.case["report_mapping"][0]["text"] = judgment["statement"]
        self.assertEqual(self.check()["judgments"]["judgment-1"]["status"], "SUPPORTED_WITHIN_SCOPE")
        self.case["report_mapping"][0]["text"] = "Test this route."
        self.assert_hold("HOLD_REPORT_MAPPING")


if __name__ == "__main__":
    unittest.main()
