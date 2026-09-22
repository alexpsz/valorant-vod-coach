import copy
import unittest

from valorant_prep.speech.feedback import annotation_impact, voice_feedback
from valorant_prep.speech.identity import anchor_reference, build_speaker_map


PEOPLE = [{"participant_id": "ally-01"}, {"participant_id": "ally-02"}]


def segment(sid, **changes):
    row = {"segment_id": sid, "source_id": "pov", "stream_index": 1,
           "source_window_ms": [int(sid[1:]) * 5000, int(sid[1:]) * 5000 + 4000],
           "source_fingerprint": {"size_bytes": 10, "mtime_ns": 20},
           "evidence_version": "e1", "acoustic_version": "a1", "embedding_model": "m1",
           "embedding": [1., 0.], "cluster_id": sid, "overlap": False,
           "source_types": ["UNKNOWN"],
           "quality": {"single_speaker": True, "reference_eligible": True, "missing_source": False}}
    row.update(changes)
    return row


def confirm(row, aid="a1", person="ally-01", **changes):
    event = {"annotation_id": aid, "segment_id": row["segment_id"],
             "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": person,
             "scope": "THIS_MATCH_SIMILAR_SPEECH", "sample_use": "CLEAN_REFERENCE",
             "anchor_reference": anchor_reference(row)}
    event.update(changes)
    return event


def mapping(segments, annotations, revision=1):
    return build_speaker_map(segments, annotations, PEOPLE, revision)


class SpeechFeedbackTests(unittest.TestCase):
    def test_no_references_has_no_predicted_accuracy_or_candidates(self):
        rows = [segment("s1"), segment("s2")]
        report = voice_feedback(rows, [], PEOPLE, mapping(rows, []))
        self.assertEqual(report["totals"]["unknown"], 2)
        self.assertEqual(report["totals"]["automatic_candidates"], 0)
        self.assertEqual(report["participants"][0]["effective_references"], 0)
        self.assertIsNone(report["participants"][0]["accuracy"])
        self.assertEqual(report["prediction_status"], "UNCALIBRATED")

    def test_manual_confirmation_is_not_candidate_and_source_is_preserved(self):
        rows = [segment("s1"), segment("s2"), segment("s3", source_id="replay")]
        events = [confirm(rows[0])]
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        person = report["participants"][0]
        self.assertEqual(person["human_confirmed_segments"], 1)
        self.assertEqual(person["effective_references"], 1)
        self.assertEqual(person["candidate_segment_ids"], ["s2"])
        self.assertEqual(report["totals"]["unknown"], 1)

    def test_confirmed_does_not_imply_usable_reference(self):
        for changes in ({"scope": "THIS_SEGMENT"}, {"sample_use": "CHALLENGE_SAMPLE"},
                        {"sample_use": "EVALUATION_ONLY"}, {"sample_use": "NONE"}):
            with self.subTest(changes=changes):
                rows = [segment("s1"), segment("s2")]
                events = [confirm(rows[0], **changes)]
                report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
                self.assertEqual(report["participants"][0]["human_confirmed_segments"], 1)
                self.assertEqual(report["participants"][0]["effective_references"], 0)
                self.assertEqual(report["totals"]["automatic_candidates"], 0)
        for changes in ({"overlap": True}, {"embedding": []}, {"embedding": [float("nan"), 0.]},
                        {"embedding_model": None}, {"quality": {"single_speaker": True, "reference_eligible": True, "missing_source": True}}):
            with self.subTest(changes=changes):
                rows = [segment("s1", **changes), segment("s2")]
                events = [confirm(rows[0])]
                report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
                self.assertEqual(report["participants"][0]["effective_references"], 0)
                self.assertEqual(report["totals"]["automatic_candidates"], 0)

    def test_mixed_cluster_keeps_individual_anchors_but_ambiguous_targets_stay_unknown(self):
        rows = [segment("s1", cluster_id="mixed"), segment("s2", cluster_id="mixed"), segment("s3")]
        events = [confirm(rows[0]), confirm(rows[1], "a2", "ally-02")]
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        self.assertEqual(report["totals"]["human_confirmed_segments"], 2)
        self.assertEqual(report["totals"]["effective_references"], 2)
        self.assertEqual(report["totals"]["automatic_candidates"], 0)
        for person, sid in zip(report["participants"], ["s1", "s2"]):
            self.assertEqual(person["reference_blockers"], [])
            self.assertEqual(person["effective_references"], 1)
            self.assertEqual(person["reference_segment_ids"], [sid])
            self.assertEqual(person["human_confirmed_segments"], 1)

    def test_state_partition_does_not_count_game_voice_or_conflict_as_unknown(self):
        rows = [segment(f"s{i}") for i in range(1, 6)]
        rows[3]["overlap"] = True
        events = [confirm(rows[0]), confirm(rows[0], "a2", "ally-02"),
                  {"annotation_id": "g", "segment_id": "s2", "action": "GAME_VOICE"},
                  {"annotation_id": "m", "segment_id": "s4", "action": "MULTIPLE_SPEAKERS"}]
        rows[4]["source_types"] = ["NON_SPEECH"]
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        totals = report["totals"]
        self.assertEqual([totals[k] for k in ["conflict", "game_voice", "unknown", "multiple_speakers", "non_speech"]], [1, 1, 1, 1, 1])
        self.assertEqual(totals["overlap"], 1)
        self.assertEqual(sum(totals[k] for k in report["counting"]["exclusive_states"]), len(rows))

    def test_revocation_withdraws_only_actual_candidates(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0])]
        before = mapping(rows, events)
        after = mapping(rows, events + [{"annotation_id": "r1", "action": "REVOKE", "supersedes": "a1"}], 2)
        impact = annotation_impact(before, after, "r1", 1, 2)
        self.assertEqual(impact["withdrawn_candidates"], 1)
        self.assertEqual(impact["added_candidates"], 0)
        self.assertEqual(impact["changes"][1]["source_id"], "pov")
        self.assertIsNone(impact["accuracy_delta"])

    def test_reassignment_is_separate_from_addition_and_withdrawal(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0])]
        after_events = events + [confirm(rows[0], "a2", "ally-02", supersedes="a1")]
        impact = annotation_impact(mapping(rows, events), mapping(rows, after_events, 2), "a2", 1, 2)
        self.assertEqual(impact["reassigned_candidates"], 1)
        self.assertEqual(impact["added_candidates"], 0)
        self.assertEqual(impact["withdrawn_candidates"], 0)
        change = next(c for c in impact["changes"] if c["segment_id"] == "s2")
        self.assertEqual((change["from_participant_id"], change["to_participant_id"]), ("ally-01", "ally-02"))

    def test_confirming_candidate_is_not_accuracy_gain_or_added_prediction(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0])]
        after_events = events + [confirm(rows[1], "a2")]
        impact = annotation_impact(mapping(rows, events), mapping(rows, after_events), "a2", 1, 2)
        self.assertEqual(impact["added_candidates"], 0)
        self.assertEqual(impact["withdrawn_candidates"], 1)
        self.assertEqual(impact["changes"][0]["change_type"], "CONFIRMED_CANDIDATE")

    def test_first_annotation_adds_candidates_but_not_its_own_confirmation(self):
        rows = [segment("s1"), segment("s2"), segment("s3", source_id="replay")]
        impact = annotation_impact(mapping(rows, []), mapping(rows, [confirm(rows[0])]), "a1", 0, 1)
        self.assertEqual(impact["added_candidates"], 1)
        self.assertEqual(impact["reassigned_candidates"], 0)
        self.assertEqual(len(impact["changes"]), 2)

    def test_conflict_retracts_propagation_and_stale_anchors_are_excluded(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0])]
        conflicted = events + [confirm(rows[0], "a2", "ally-02")]
        report = voice_feedback(rows, conflicted, PEOPLE, mapping(rows, conflicted))
        self.assertEqual(report["totals"]["conflict"], 1)
        self.assertEqual(report["totals"]["effective_references"], 0)
        impact = annotation_impact(mapping(rows, events), mapping(rows, conflicted), "a2", 1, 2)
        self.assertEqual(impact["withdrawn_candidates"], 1)
        rows[0]["evidence_version"] = "e2"
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        self.assertEqual(report["totals"]["stale_annotations"], 1)
        self.assertEqual(report["totals"]["effective_references"], 0)

    def test_feedback_does_not_mutate_inputs_and_text_change_has_no_identity_impact(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0])]
        state = mapping(rows, events)
        original = copy.deepcopy((rows, events, state))
        voice_feedback(rows, events, PEOPLE, state)
        self.assertEqual((rows, events, state), original)
        after = copy.deepcopy(state)
        after["assignments"][0]["text_corrected"] = "corrected"
        self.assertEqual(annotation_impact(state, after, "t1", 1, 2)["changes"], [])

    def test_duplicate_active_references_count_one_usable_segment(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0]), confirm(rows[0], "a2")]
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        self.assertEqual(report["participants"][0]["effective_references"], 1)
        self.assertEqual(report["participants"][0]["effective_reference_annotations"], 2)
        self.assertEqual(report["participants"][0]["reference_blockers"], [])

    def test_blockers_explain_scope_use_quality_and_missing_embedding_without_predictions(self):
        rows = [segment("s1"), segment("s2"), segment("s3", overlap=True), segment("s4", embedding=[])]
        events = [confirm(rows[0], scope="THIS_SEGMENT"),
                  confirm(rows[1], "a2", sample_use="EVALUATION_ONLY"),
                  confirm(rows[2], "a3"), confirm(rows[3], "a4")]
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        person = report["participants"][0]
        reasons = {b["code"]: b["segment_ids"] for b in person["reference_blockers"]}
        self.assertEqual(reasons, {"SEGMENT_ONLY_SCOPE": ["s1"], "NOT_REFERENCE_USE": ["s2"],
                                  "INELIGIBLE_SAMPLE": ["s3"], "MISSING_EMBEDDING": ["s4"]})
        self.assertEqual(person["human_confirmed_segments"], 4)
        self.assertEqual(person["effective_references"], 0)
        self.assertEqual(person["automatic_candidates"], 0)
        self.assertTrue(report["counting"]["reference_blocker_reasons_overlap"])

    def test_stale_reference_retains_declared_person_but_revoked_reference_has_no_blocker(self):
        rows = [segment("s1"), segment("s2")]
        events = [confirm(rows[0])]
        rows[0]["evidence_version"] = "e2"
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        self.assertEqual(report["participants"][0]["reference_blockers"],
                         [{"code": "STALE_REFERENCE", "count": 1, "segment_ids": ["s1"]}])
        self.assertEqual(report["participants"][0]["human_confirmed_segments"], 0)
        events.append({"annotation_id": "r1", "action": "REVOKE", "supersedes": "a1"})
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        self.assertEqual(report["participants"][0]["reference_blockers"], [])

    def test_reclustered_anchor_remains_effective_with_resolved_segment_id(self):
        rows = [segment("s1"), segment("s2", cluster_id="mixed")]
        events = [confirm(rows[0]), confirm(rows[1], "a2", "ally-02")]
        rows[0].update(segment_id="resegmented-s1", cluster_id="mixed")
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        self.assertEqual(report["participants"][0]["reference_blockers"], [])
        self.assertEqual(report["participants"][0]["effective_references"], 1)
        self.assertEqual(report["participants"][0]["reference_segment_ids"], ["resegmented-s1"])

    def test_legacy_missing_binding_and_conflicting_review_are_explained(self):
        rows = [segment("s1"), segment("s2")]
        legacy = confirm(rows[0])
        del legacy["anchor_reference"]
        events = [legacy, confirm(rows[1], "a2"), confirm(rows[1], "a3", "ally-02")]
        report = voice_feedback(rows, events, PEOPLE, mapping(rows, events))
        reasons = {b["code"]: b["segment_ids"] for b in report["participants"][0]["reference_blockers"]}
        self.assertEqual(reasons["REFERENCE_BINDING_MISSING"], ["s1"])
        self.assertEqual(reasons["CONFLICTING_ANNOTATIONS"], ["s2"])
        self.assertNotIn("MIXED_CLUSTER", reasons)


if __name__ == "__main__":
    unittest.main()
