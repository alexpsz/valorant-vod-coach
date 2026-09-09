"""Synthetic contract checks only; never open or decode a source recording."""
from __future__ import annotations

import copy
import unittest

from test_report_contract import make_review, render_report
import test_acceptance

validator = test_acceptance.validator


def with_identity(review=None, inferred=False):
    review = review or make_review()
    audio = copy.deepcopy(review["evidence_index"][2])
    audio.update(evidence_id="speech-test", kind="AUDIO_SEGMENT", vod_id=review["source"]["vod_id"], stream_index=1)
    confirmation = copy.deepcopy(audio)
    confirmation.update(evidence_id="confirmation-test", kind="USER_CONFIRMATION")
    confirmation["speaker_confirmation"] = {"annotation_id": "annotation-1", "participant_id": "ally-01", "match_id": "match-test", "scope": "THIS_MATCH_SIMILAR_SPEECH" if inferred else "THIS_SEGMENT"}
    if inferred:
        confirmation["source_time"] = {"start_ms": 1000, "key_ms": 1500, "end_ms": 2000}
        confirmation["round_ref"] = None
    review["evidence_index"].extend([audio, confirmation])
    state = "INFERRED_FROM_USER_ANCHOR" if inferred else "MANUAL_USER_CONFIRMATION"
    registry = {
        "schema_version": "valorant-speaker-identity.v1", "match_id": "match-test",
        "participants": ["ally-01"],
        "anchors": [{"anchor_id": "anchor-1", "participant_id": "ally-01", "match_id": "match-test", "evidence_ref": "confirmation-test", "scope": "THIS_MATCH_SIMILAR_SPEECH" if inferred else "THIS_SEGMENT", "active": True, "clean_single_speaker": True}],
        "policies": [],
        "assignments": [{"assignment_id": "assignment-1", "segment_id": "segment-1", "participant_id": "ally-01", "match_id": "match-test", "identity_state": state, "human_confirmed_this_segment": not inferred, "segment_evidence_ref": "speech-test", "anchor_refs": ["anchor-1"], "policy_ref": "policy-1" if inferred else None, "model_id": "test-model" if inferred else None, "config_fingerprint": "test-config" if inferred else None, "overlap": False, "source_type": "HUMAN_SPEECH"}],
    }
    if inferred:
        policy_evidence = copy.deepcopy(audio)
        policy_evidence.update(evidence_id="policy-evidence", kind="POLICY_VALIDATION", integrity_status="HASHED", sha256="a" * 64, artifact="policy-acceptance.json")
        review["evidence_index"].append(policy_evidence)
        registry["policies"] = [{"policy_id": "policy-1", "version": "v1", "model_id": "test-model", "config_fingerprint": "test-config", "acceptance_status": "VALIDATED", "validation_evidence_refs": ["policy-evidence"]}]
        policy_evidence["policy_validation"] = {k: v for k, v in registry["policies"][0].items() if k != "validation_evidence_refs"}
    review["speaker_identity"] = registry
    if not review.get("communications"):
        review["communications"] = [{"claim_status": "INFERRED", "call": {}}]
    chain = review["communications"][0]
    chain.update(speaker_label="ally-01", speaker_attribution_basis=state, speaker_identity_ref="assignment-1")
    chain["call"].update(status="OBSERVED", at_ms=audio["source_time"]["key_ms"], evidence_refs=["speech-test"])
    return review


class SpeakerIdentityTests(unittest.TestCase):
    def test_manual_original_segment_and_inferred_target_render(self):
        for inferred in (False, True):
            review = with_identity(inferred=inferred)
            render_report.validate_review(review)
            self.assertIn("ally-01", render_report.render_markdown(review))
            self.assertEqual("OBSERVED", review["communications"][0]["call"]["status"])
            self.assertEqual("INFERRED", review["communications"][0]["claim_status"])

    def test_both_validators_accept_supported_mixed_identity(self):
        helper = test_acceptance.AcceptanceContractTests()
        source = helper.valid_review()["source"]
        manifest = {"videos": [{"vod_id": source["vod_id"], "container": {"duration_ms": source["duration_ms"]}}]}
        for inferred in (False, True):
            review = with_identity(helper.valid_review(), inferred)
            result = validator.validate_review(manifest, review)
            self.assertTrue(result.ok, result.errors)

    def test_fail_closed_mutations(self):
        mutations = {
            "missing assignment": lambda r: r["communications"][0].pop("speaker_identity_ref"),
            "arbitrary name": lambda r: r["communications"][0].update(speaker_label="ally-05"),
            "wrong participant": lambda r: r["speaker_identity"]["assignments"][0].update(participant_id="enemy-01"),
            "wrong match": lambda r: r["speaker_identity"]["assignments"][0].update(match_id="another-match"),
            "missing anchor": lambda r: r["speaker_identity"]["assignments"][0].update(anchor_refs=["missing"]),
            "wrong original identity": lambda r: r["evidence_index"][-2]["speaker_confirmation"].update(participant_id="ally-05"),
            "revoked anchor": lambda r: r["speaker_identity"]["anchors"][0].update(active=False),
            "single segment scope": lambda r: r["speaker_identity"]["anchors"][0].update(scope="THIS_SEGMENT"),
            "overlap": lambda r: r["speaker_identity"]["assignments"][0].update(overlap=True),
            "game voice": lambda r: r["speaker_identity"]["assignments"][0].update(source_type="GAME_VOICE"),
            "unknown source": lambda r: r["speaker_identity"]["assignments"][0].update(source_type="UNKNOWN"),
            "unvalidated": lambda r: r["speaker_identity"]["policies"][0].update(acceptance_status="UNVALIDATED"),
            "missing validation refs": lambda r: r["speaker_identity"]["policies"][0].update(validation_evidence_refs=[]),
            "wrong acceptance record": lambda r: r["evidence_index"][-1]["policy_validation"].update(model_id="different"),
            "wrong model": lambda r: r["speaker_identity"]["assignments"][0].update(model_id="different"),
            "wrong config": lambda r: r["speaker_identity"]["assignments"][0].update(config_fingerprint="different"),
            "inferred promoted": lambda r: r["speaker_identity"]["assignments"][0].update(human_confirmed_this_segment=True),
            "wrong call window": lambda r: r["communications"][0]["call"].update(at_ms=1),
            "wrong call refs": lambda r: r["communications"][0]["call"].update(evidence_refs=["ev-3"]),
            "causation observed": lambda r: r["communications"][0].update(claim_status="OBSERVED"),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                review = with_identity(inferred=True)
                mutate(review)
                with self.assertRaises(render_report.ReviewValidationError):
                    render_report.validate_review(review)
                # Same positive identity gate is called by acceptance validation.
                with self.assertRaises(render_report.ReviewValidationError):
                    render_report.validate_speaker_identities(review)

    def test_manual_confirmation_cannot_move_to_another_window(self):
        review = with_identity()
        review["evidence_index"][-1]["source_time"]["start_ms"] -= 1
        with self.assertRaises(render_report.ReviewValidationError):
            render_report.validate_review(review)

    def test_anonymous_audible_game_content_does_not_require_identity(self):
        review = with_identity()
        row = review["speaker_identity"]["assignments"][0]
        row.update(identity_state="UNKNOWN", participant_id=None, human_confirmed_this_segment=False, source_type="GAME_VOICE", anchor_refs=[])
        review["communications"][0].update(speaker_label="unknown", speaker_attribution_basis="UNKNOWN")
        render_report.validate_review(review)


if __name__ == "__main__":
    unittest.main()
