import copy
import unittest

from valorant_prep.speech import anchor_reference, build_speaker_map, recommend_segments
from valorant_prep.speech.identity import cosine


def segment(sid, cluster="c1", vector=None, **changes):
    value = {"segment_id": sid, "source_id": "pov", "stream_index": 2,
             "source_window_ms": [int(sid[1:])*5000, int(sid[1:])*5000+4000],
             "source_fingerprint": {"size_bytes": 99, "mtime_ns": 100}, "evidence_version": "extract1",
             "acoustic_version": "acoustic1", "embedding_model": "real-backend-id", "cluster_id": cluster,
             "embedding": vector or [1., 0.], "overlap": False, "text_raw": "原始文本",
             "source_types": ["UNKNOWN"], "quality": {"single_speaker": True, "reference_eligible": True,
             "missing_source": False}}
    value.update(changes)
    return value


def confirm(s, aid="a1", person="ally-01", **changes):
    value = {"annotation_id": aid, "action": "CONFIRM_SINGLE_SPEAKER", "segment_id": s["segment_id"],
             "participant_id": person, "scope": "THIS_MATCH_SIMILAR_SPEECH", "anchor_reference": anchor_reference(s)}
    value.update(changes)
    return value


PEOPLE = [{"participant_id": "ally-01"}, {"participant_id": "ally-02"}]


class IdentityTests(unittest.TestCase):
    def mapping(self, segments, annotations, config=None):
        return build_speaker_map(segments, annotations, PEOPLE, 7, config)

    def test_one_anchor_propagates_to_multiple_clusters_not_named_report(self):
        ss = [segment("s1"), segment("s2"), segment("s3", "c2")]
        result = self.mapping(ss, [confirm(ss[0])])
        self.assertEqual(result["counts"]["human_confirmed_segments"], 1)
        self.assertEqual(result["counts"]["automatic_inferred_segments"], 2)
        self.assertEqual(result["assignments"][2]["reference_annotation_ids"], ["a1"])
        self.assertEqual(result["assignments"][2]["claim_status"], "INFERRED")
        self.assertFalse(result["assignments"][2]["named_report_eligible"])
        self.assertEqual(recommend_segments(ss, result), [])

    def test_revoke_and_supersede_recompute_without_source_changes(self):
        ss = [segment("s1"), segment("s2")]
        annotations = [confirm(ss[0]), {"annotation_id": "r1", "action": "REVOKE", "supersedes": "a1"}]
        self.assertEqual(self.mapping(ss, annotations)["counts"]["automatic_candidates"], 0)
        annotations += [confirm(ss[0], "a2", "ally-02", supersedes="a1")]
        self.assertEqual(self.mapping(ss, annotations)["assignments"][1]["participant_id"], "ally-02")

    def test_mixed_cluster_and_overlap_never_blanket_named(self):
        ss = [segment("s1"), segment("s2"), segment("s3"), segment("s4", "other", overlap=True)]
        result = self.mapping(ss, [confirm(ss[0]), confirm(ss[1], "a2", "ally-02")])
        self.assertEqual(result["assignments"][2]["identity_state"], "UNKNOWN")
        self.assertEqual(result["assignments"][2]["reason"], "LOW_SIMILARITY_OR_COMPETING_REFERENCE")
        self.assertEqual(result["assignments"][3]["identity_state"], "UNKNOWN")

    def test_mixed_group_uses_individual_references_and_matches_individual_targets(self):
        ss = [segment("s1", vector=[1., 0.]), segment("s2", vector=[0., 1.]),
              segment("s3", vector=[.99, .01]), segment("s4", vector=[.01, .99])]
        result = self.mapping(ss, [confirm(ss[0]), confirm(ss[1], "a2", "ally-02")])
        self.assertIn("c1", result["mixed_cluster_ids"])
        self.assertEqual([r["participant_id"] for r in result["assignments"]],
                         ["ally-01", "ally-02", "ally-01", "ally-02"])
        for row, reference in zip(result["assignments"][2:], ["a1", "a2"]):
            self.assertEqual(row["reference_annotation_ids"], [reference])
            self.assertEqual(row["identity_state"], "INFERRED_FROM_USER_ANCHOR")
            self.assertTrue(row["cluster_identity_mixed"])
            self.assertFalse(row["human_confirmed_this_segment"])
            self.assertFalse(row["named_report_eligible"])
        self.assertFalse(result["policy"]["cluster_identity_propagation"])

    def test_excluded_segment_does_not_disqualify_other_references_in_its_group(self):
        for action in ("GAME_VOICE", "UNKNOWN", "MULTIPLE_SPEAKERS"):
            with self.subTest(action=action):
                ss = [segment("s1"), segment("s2"), segment("s3")]
                annotations = [confirm(ss[0]), {"annotation_id": "exclude", "action": action, "segment_id": "s2"}]
                result = self.mapping(ss, annotations)
                self.assertIsNone(result["assignments"][1]["participant_id"])
                self.assertEqual(result["assignments"][1]["reason"], action)
                self.assertEqual(result["assignments"][2]["participant_id"], "ally-01")
                annotations.append({"annotation_id": "revoke", "action": "REVOKE", "supersedes": "a1"})
                self.assertEqual(self.mapping(ss, annotations)["counts"]["automatic_candidates"], 0)

    def test_reused_group_name_never_allows_cross_source_or_changed_acoustics(self):
        ss = [segment("s1"), segment("s2", source_id="replay"),
              segment("s3", acoustic_version="new-acoustics")]
        result = self.mapping(ss, [confirm(ss[0])])
        self.assertEqual(result["counts"]["automatic_candidates"], 0)

    def test_excluded_reference_itself_never_propagates(self):
        for action in ("GAME_VOICE", "UNKNOWN", "MULTIPLE_SPEAKERS"):
            with self.subTest(action=action):
                ss = [segment("s1"), segment("s2")]
                aa = [confirm(ss[0]), {"annotation_id": "exclude", "action": action, "segment_id": "s1"}]
                result = self.mapping(ss, aa)
                self.assertEqual(result["assignments"][0]["identity_state"], "CONFLICT")
                self.assertEqual(result["counts"]["human_reference_annotations"], 0)
                self.assertEqual(result["counts"]["automatic_candidates"], 0)

    def test_game_voice_reject_unknown_and_text_independent(self):
        ss = [segment("s1"), segment("s2", "c2"), segment("s3", "c3"), segment("s4", "c4")]
        aa = [confirm(ss[0]), {"annotation_id": "g", "action": "GAME_VOICE", "segment_id": "s2"},
              {"annotation_id": "r", "action": "REJECT_CANDIDATE", "segment_id": "s3", "participant_id": "ally-01"},
              {"annotation_id": "u", "action": "UNKNOWN", "segment_id": "s4"},
              {"annotation_id": "t", "action": "CORRECT_TEXT", "segment_id": "s1", "text_corrected": "修订文本"}]
        result = self.mapping(ss, aa)
        self.assertTrue(all(r["participant_id"] is None for r in result["assignments"][1:]))
        self.assertEqual(ss[0]["text_raw"], "原始文本")
        self.assertEqual(result["assignments"][0]["text_corrected"], "修订文本")
        self.assertEqual(result["counts"]["human_reference_annotations"], 1)

    def test_model_evidence_change_and_recluster_anchor_scope(self):
        ss = [segment("s1"), segment("s2", embedding_model="changed-model")]
        a = confirm(ss[0])
        self.assertIsNone(self.mapping(ss, [a])["assignments"][1]["participant_id"])
        reclustered = copy.deepcopy(ss)
        reclustered[0].update(segment_id="new-run-s1", cluster_id="new-c", acoustic_version="new")
        self.assertTrue(self.mapping(reclustered, [a])["assignments"][0]["human_confirmed_this_segment"])
        reclustered[0]["evidence_version"] = "different-extract"
        self.assertEqual(self.mapping(reclustered, [a])["stale_annotation_ids"], ["a1"])

    def test_legacy_absent_scope_cannot_propagate(self):
        ss = [segment("s1"), segment("s2")]
        a = confirm(ss[0])
        del a["scope"]
        result = self.mapping(ss, [a])
        self.assertEqual(result["counts"]["human_confirmed_segments"], 1)
        self.assertEqual(result["counts"]["automatic_candidates"], 0)

    def test_bad_second_sample_not_an_anchor_and_predictions_never_bootstrap(self):
        ss = [segment("s1"), segment("s2", overlap=True), segment("s3", "c3", vector=[.7, .7])]
        aa = [confirm(ss[0]), confirm(ss[1], "a2")]
        result = self.mapping(ss, aa)
        self.assertEqual(result["counts"]["human_reference_annotations"], 1)
        self.assertIsNone(result["assignments"][2]["participant_id"])
        forged = {"annotation_id": "fake", "action": "INFERRED_FROM_USER_ANCHOR", "segment_id": "s3", "participant_id": "ally-01"}
        self.assertEqual(self.mapping(ss, [forged])["counts"]["human_reference_annotations"], 0)

    def test_competing_people_and_nonfinite_vectors(self):
        ss = [segment("s1"), segment("s2", "c2", vector=[.99, .01]), segment("s3", "c3")]
        result = self.mapping(ss, [confirm(ss[0]), confirm(ss[1], "a2", "ally-02")])
        self.assertEqual(result["assignments"][2]["identity_state"], "UNKNOWN")
        self.assertIsNone(cosine([float("nan")], [1]))
        self.assertIsNone(cosine([0], [1]))

    def test_no_forced_five_and_one_card_per_actual_cluster(self):
        ss = [segment("s1"), segment("s2"), segment("s3", "c2"), segment("s4", "c3")]
        self.assertEqual(len(recommend_segments(ss)), 3)

    def test_boolean_cannot_claim_policy_acceptance(self):
        ss = [segment("s1"), segment("s2")]
        result = self.mapping(ss, [confirm(ss[0])], {"policy": {"acceptance_status": "VALIDATED", "named_inference_allowed": True}})
        self.assertFalse(result["policy"]["named_inference_allowed"])

    def test_only_clean_reference_sample_use_propagates(self):
        ss = [segment("s1"), segment("s2")]
        for use in ("CHALLENGE_SAMPLE", "EVALUATION_ONLY", "NONE", "CORRECTION_ONLY", False):
            with self.subTest(use=use):
                result = self.mapping(ss, [confirm(ss[0], sample_use=use)])
                self.assertEqual(result["counts"]["human_reference_annotations"], 0)
                self.assertEqual(result["counts"]["automatic_inferred_segments"], 0)
        self.assertEqual(self.mapping(ss, [confirm(ss[0], sample_use="CLEAN_REFERENCE")])["counts"]["automatic_inferred_segments"], 1)

    def test_rejection_of_active_reference_is_conflict_not_continued_propagation(self):
        ss = [segment("s1"), segment("s2")]
        aa = [confirm(ss[0]), {"annotation_id": "r", "action": "REJECT_CANDIDATE", "segment_id": "s1", "participant_id": "ally-01"}]
        result = self.mapping(ss, aa)
        self.assertEqual(result["assignments"][0]["identity_state"], "CONFLICT")
        self.assertEqual(result["counts"]["human_reference_annotations"], 0)
        self.assertEqual(result["counts"]["automatic_inferred_segments"], 0)


if __name__ == "__main__":
    unittest.main()
