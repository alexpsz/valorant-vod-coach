from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(SKILL_ROOT / "scripts"))

import validate_run as validator  # noqa: E402


class AcceptanceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not validator.DEFAULT_MANIFEST.is_file():
            raise unittest.SkipTest("Private acceptance corpus is not distributed; gameplay acceptance not assessed")
        cls.manifest = validator.load_json(
            validator.DEFAULT_MANIFEST
        )
        cls.ledger = validator.load_jsonl(
            validator.DEFAULT_USE_LEDGER
        )

    def valid_review(self) -> dict:
        vod_id = validator.ROLE_VOD_IDS["CALIBRATION"]
        duration_ms = next((v["container"]["duration_ms"] for v in getattr(self, "manifest", {}).get("videos", []) if v["vod_id"] == vod_id), 2400000)
        evidence = [
            {
                "evidence_id": f"ev{i}",
                "source_time": {
                    "start_ms": i * 10000,
                    "key_ms": i * 10000 + 500,
                    "end_ms": i * 10000 + 1000,
                },
            }
            for i in (1, 2, 3)
        ]
        candidates = [
            {
                "candidate_id": f"c{i}",
                "round_ref": "r1",
                "time": item["source_time"],
                "trigger_types": ["MANUAL"],
                "trigger_evidence_refs": [item["evidence_id"]],
                "selection_status": "SELECTED",
                "selection_reason": "Frozen calibration opportunity",
            }
            for i, item in zip((1, 2, 3), evidence)
        ]
        events = [
            {
                "event_id": f"event{i}",
                "time": item["source_time"],
                "observation": "Visible first-person fact.",
                "interpretation": "Bounded interpretation.",
                "alternative_explanation": "A plausible alternative remains.",
                "counterfactual_or_next_action": "Test a narrower action.",
                "evidence_refs": [item["evidence_id"]],
                "assertion_tags": [],
            }
            for i, item in zip((1, 2, 3), evidence)
        ]
        return {
            "schema_version": "1.0.0",
            "source": {
                "vod_id": vod_id,
                "duration_ms": duration_ms,
                "audio": {
                    "mode": "SINGLE_MIXED",
                    "stream_count": 1,
                    "track_mapping_status": "UNVERIFIED",
                    "speaker_attribution": "UNKNOWN",
                },
            },
            "coverage_summary": {
                "coverage_status": "ASSESSED",
                "coarse_expected_nodes": 100,
                "coarse_observed_nodes": 100,
                "candidate_event_count": 3,
                "review_set_count": 3,
                "evidence_window_count": 3,
                "event_card_count": 3,
                "assessed_round_count": 1,
                "not_assessed_round_count": 0,
                "notes": [],
            },
            "round_ledger": [
                {
                    "round_id": "r1",
                    "round_number": 1,
                    "coverage_status": "ASSESSED",
                    "evidence_refs": ["ev1"],
                }
            ],
            "candidate_events": candidates,
            "review_set": {
                "review_set_id": "rs1",
                "selection_policy": "Frozen candidate universe",
                "coverage_status": "ASSESSED",
                "selected_candidate_refs": ["c1", "c2", "c3"],
                "excluded_candidate_refs": [],
                "deferred_candidate_refs": [],
                "frozen_config_fingerprint": "config-v1",
            },
            "evidence_windows": [
                {
                    "window_id": f"w{i}",
                    "candidate_ref": f"c{i}",
                    "time": item["source_time"],
                    "coverage_status": "ASSESSED",
                    "evidence_refs": [item["evidence_id"]],
                }
                for i, item in zip((1, 2, 3), evidence)
            ],
            "executive_summary": {
                "outcome": "Calibration example only.",
                "main_takeaway": "The conclusion remains evidence bounded.",
                "evidence_refs": ["ev1"],
                "assertion_tags": [],
            },
            "strengths": [],
            "patterns": [
                {
                    "pattern_id": "p1",
                    "summary": "Two supports and one counterexample.",
                    "opportunity_definition": "Every assessed first-contact event in the frozen set.",
                    "opportunity_refs": ["event1", "event2", "event3"],
                    "support_refs": ["event1", "event2"],
                    "counterexample_refs": ["event3"],
                    "counterexample_search": "FOUND: all opportunities in the frozen set were inspected.",
                    "evidence_refs": ["ev1", "ev2", "ev3"],
                    "assertion_tags": [],
                }
            ],
            "events": events,
            "communications": [],
            "rubric_summary": {
                "engagement_geometry": {
                    "rating": "INSUFFICIENT_EVIDENCE",
                    "evidence_refs": [],
                }
            },
            "score_progression": [],
            "evidence_index": evidence,
        }

    def promoted_manifest(self, release_status: str) -> dict:
        promoted = copy.deepcopy(self.manifest)
        target_index = validator.RELEASE_LEVELS.index(release_status)
        evidence_ref = (validator.CORPUS_DIRECTORY / "README.md").relative_to(PROJECT_ROOT).as_posix()
        for index, level in enumerate(validator.RELEASE_LEVELS):
            gate = promoted["gate_evidence"][level]
            if index <= target_index:
                gate["status"] = "PASS"
                gate["evidence_refs"] = [evidence_ref]
                gate["checks"] = {
                    check: True for check in validator.GATE_REQUIREMENTS[level]
                }
            else:
                gate["status"] = "NOT_RUN"
                gate["evidence_refs"] = []
                gate["checks"] = {}
        promoted["release_status"] = release_status
        if target_index >= validator.RELEASE_LEVELS.index("CALIBRATED"):
            promoted["freeze"]["candidate_configuration_frozen"] = True
            promoted["release_claims"]["gameplay_report_accepted"] = True
            promoted["evidence_state"]["gameplay"] = (
                "PASS" if release_status == "BLIND_ACCEPTED" else "PARTIAL"
            )
        if release_status == "REGRESSION_GREEN":
            promoted["freeze"]["blind_state"] = "READY"
        elif release_status == "BLIND_ACCEPTED":
            promoted["freeze"]["blind_state"] = "ACCEPTED"
        else:
            promoted["freeze"]["blind_state"] = "SEALED"
        return promoted

    def test_manifest_is_design_ready_only_with_frozen_roles(self) -> None:
        result = validator.validate_manifest(self.manifest)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.metrics["release_status"], "DESIGN_READY")
        self.assertFalse(result.metrics["three_vods_end_to_end_passed"])
        self.assertEqual(result.metrics["metadata"], "PASS")
        self.assertEqual(result.metrics["independent_audio_tracks"], "LIMITATION")
        self.assertEqual(result.metrics["full_decode"], "UNVERIFIED")
        self.assertEqual(result.metrics["gameplay"], "NOT_RUN")

    def test_release_cannot_be_promoted_by_assertion(self) -> None:
        mutated = copy.deepcopy(self.manifest)
        mutated["release_status"] = "MEDIA_RUNTIME_READY"
        mutated["release_claims"]["three_vods_end_to_end_passed"] = True
        result = validator.validate_manifest(mutated)
        self.assertFalse(result.ok)
        self.assertTrue(any("requires gate_evidence.MEDIA_RUNTIME_READY" in error for error in result.errors))
        self.assertTrue(any("end_to_end" in error for error in result.errors))

    def test_all_five_release_levels_are_representable_with_contiguous_evidence(self) -> None:
        for release_status in validator.RELEASE_LEVELS:
            with self.subTest(release_status=release_status):
                promoted = self.promoted_manifest(release_status)
                result = validator.validate_manifest(promoted)
                self.assertTrue(result.ok, result.errors)

    def test_role_swap_fails(self) -> None:
        mutated = copy.deepcopy(self.manifest)
        mutated["videos"][0]["role"] = "BLIND"
        result = validator.validate_manifest(mutated)
        self.assertFalse(result.ok)
        self.assertTrue(any("role must be CALIBRATION" in error for error in result.errors))

    def test_real_sources_match_stat_snapshots_without_payload_read(self) -> None:
        paths = [Path(video["source"]["path"]) for video in self.manifest["videos"]]
        if not all(path.exists() for path in paths):
            self.skipTest("acceptance source paths are not mounted")
        result = validator.validate_source_stats(self.manifest)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.metrics["source_stat_checked"], 3)
        self.assertFalse(result.metrics["source_payload_opened"])

    def test_metadata_only_blind_ledger_preserves_eligibility(self) -> None:
        result = validator.validate_use_ledger(self.manifest, self.ledger)
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.metrics["blind_eligibility"], "ELIGIBLE_SEALED")
        self.assertEqual(result.metrics["blind_content_runs"], 0)

    def test_blind_tuning_permanently_disqualifies_fixture(self) -> None:
        mutated = copy.deepcopy(self.ledger)
        blind = next(entry for entry in mutated if entry["role"] == "BLIND")
        blind.update(
            {
                "access_level": "CONTENT",
                "purpose": "THRESHOLD_TUNING",
                "content_accessed": True,
                "used_for_tuning": True,
                "candidate_configuration_frozen": True,
            }
        )
        result = validator.validate_use_ledger(self.manifest, mutated)
        self.assertFalse(result.ok)
        self.assertEqual(result.metrics["blind_eligibility"], "DISQUALIFIED_FOR_BLIND")

    def test_blind_opened_before_candidate_freeze_fails(self) -> None:
        mutated = copy.deepcopy(self.ledger)
        blind = next(entry for entry in mutated if entry["role"] == "BLIND")
        blind.update(
            {
                "access_level": "CONTENT",
                "purpose": "BLIND_ACCEPTANCE",
                "content_accessed": True,
                "used_for_tuning": False,
                "candidate_configuration_frozen": False,
            }
        )
        result = validator.validate_use_ledger(self.manifest, mutated)
        self.assertFalse(result.ok)
        self.assertTrue(any("manifest, not ledger" in error for error in result.errors))

    def test_ledger_self_report_cannot_override_unfrozen_manifest(self) -> None:
        mutated = copy.deepcopy(self.ledger)
        blind = next(entry for entry in mutated if entry["role"] == "BLIND")
        blind.update(
            {
                "access_level": "CONTENT",
                "purpose": "BLIND_ACCEPTANCE",
                "content_accessed": True,
                "used_for_tuning": False,
                "candidate_configuration_frozen": True,
            }
        )
        result = validator.validate_use_ledger(self.manifest, mutated)
        self.assertFalse(result.ok)
        self.assertEqual(result.metrics["blind_eligibility"], "DISQUALIFIED_FOR_BLIND")
        self.assertTrue(any("manifest, not ledger" in error for error in result.errors))
        self.assertTrue(any("state is SEALED" in error for error in result.errors))

    def test_blind_content_must_bind_same_authoritative_freeze_id(self) -> None:
        manifest = self.promoted_manifest("REGRESSION_GREEN")
        ledger = copy.deepcopy(self.ledger)
        ledger.append(
            {
                "schema_version": "valorant-vod-acceptance-use.v1",
                "event_id": "blind-run-1",
                "vod_id": validator.ROLE_VOD_IDS["BLIND"],
                "role": "BLIND",
                "freeze_id": "different-freeze",
                "access_level": "CONTENT",
                "purpose": "BLIND_ACCEPTANCE",
                "content_accessed": True,
                "used_for_tuning": False,
                "candidate_configuration_frozen": True,
            }
        )
        result = validator.validate_use_ledger(manifest, ledger)
        self.assertFalse(result.ok)
        self.assertTrue(any("freeze_id does not match" in error for error in result.errors))

    def test_unknown_access_level_and_purpose_are_rejected(self) -> None:
        mutated = copy.deepcopy(self.ledger)
        mutated[0]["access_level"] = "READ_SOME"
        mutated[0]["purpose"] = "JUST_LOOKING"
        result = validator.validate_use_ledger(self.manifest, mutated)
        self.assertFalse(result.ok)
        self.assertTrue(any("unknown access_level" in error for error in result.errors))
        self.assertTrue(any("unknown purpose" in error for error in result.errors))

    def test_current_matrix_matches_manifest_and_synthetic_source_metrics(self) -> None:
        matrix = validator.load_json(
            validator.DEFAULT_MATRIX
        )
        manifest_result = validator.validate_manifest(self.manifest)
        # Matrix contracts must also run on clones without private VODs.
        # The separate guarded real-source test still verifies local stat data.
        source_result = validator.ValidationResult(
            metrics={"source_stat_checked": len(self.manifest["videos"]),
                     "source_payload_opened": False}
        )
        result = validator.validate_matrix(
            self.manifest,
            matrix,
            manifest_result=manifest_result,
            source_stat_result=source_result,
        )
        self.assertTrue(result.ok, result.errors)
        self.assertTrue(result.metrics["matrix_live_source_checked"])

    def test_matrix_status_drift_is_rejected(self) -> None:
        matrix = validator.load_json(
            validator.DEFAULT_MATRIX
        )
        matrix["gates"][2]["status"] = "UNVERIFIED"
        result = validator.validate_matrix(
            self.manifest,
            matrix,
            manifest_result=validator.validate_manifest(self.manifest),
            source_stat_result=validator.ValidationResult(
                metrics={"source_stat_checked": len(self.manifest["videos"]),
                         "source_payload_opened": False}
            ),
        )
        self.assertFalse(result.ok)
        self.assertTrue(any("C_METADATA" in error for error in result.errors))

    def test_valid_review_has_complete_universe_denominator_and_counterexample(self) -> None:
        result = validator.validate_review(self.manifest, self.valid_review())
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(result.metrics["substantive_evidence_coverage"], 1.0)
        self.assertEqual(result.metrics["coverage_universe_size"], 3)
        self.assertEqual(result.metrics["coverage_accounted"], 3)

    def test_candidate_universe_partition_gap_fails(self) -> None:
        review = self.valid_review()
        review["review_set"]["selected_candidate_refs"].remove("c3")
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("universe does not reconcile" in error for error in result.errors))

    def test_selected_candidate_without_assessed_window_fails(self) -> None:
        review = self.valid_review()
        review["evidence_windows"][2]["coverage_status"] = "NOT_ASSESSED"
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("lack an ASSESSED evidence window" in error for error in result.errors))

    def test_pattern_without_opportunity_denominator_fails(self) -> None:
        review = self.valid_review()
        review["patterns"][0]["opportunity_refs"] = []
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("non-empty denominator" in error for error in result.errors))

    def test_pattern_cannot_silently_omit_counterexample_search(self) -> None:
        review = self.valid_review()
        review["patterns"][0]["counterexample_refs"] = []
        review["patterns"][0]["counterexample_search"] = ""
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("NONE_FOUND_IN_FROZEN_UNIVERSE" in error for error in result.errors))

    def test_out_of_range_evidence_fails(self) -> None:
        review = self.valid_review()
        review["evidence_index"][0]["source_time"]["end_ms"] = 999999999
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("outside" in error for error in result.errors))

    def test_dangling_substantive_evidence_ref_fails_coverage(self) -> None:
        review = self.valid_review()
        review["events"][0]["evidence_refs"] = ["missing-evidence"]
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertLess(result.metrics["substantive_evidence_coverage"], 1.0)

    def test_prohibited_assertion_tag_fails(self) -> None:
        review = self.valid_review()
        review["events"][0]["assertion_tags"] = ["unseen_enemy_location_as_fact"]
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("prohibited assertion" in error for error in result.errors))

    def test_single_mixed_audio_cannot_attribute_speaker(self) -> None:
        review = self.valid_review()
        review["communications"] = [
            {
                "speaker_attribution_basis": "MANUAL_USER_CONFIRMATION",
                "claim_status": "INFERRED",
            }
        ]
        result = validator.validate_review(self.manifest, review)
        self.assertFalse(result.ok)
        self.assertTrue(any("attributes a speaker" in error for error in result.errors))

    def test_source_manifest_and_track_map_enumerate_all_streams(self) -> None:
        expected = self.manifest["videos"][0]
        source = expected["source"]
        source_manifest = {
            "schema_version": "valorant-vod-source-manifest.v1",
            "status": "PASS",
            "metadata_probe_status": "PASS",
            "source": {
                "source_id": "vod-1234567890abcdef",
                "absolute_path": source["path"],
                "file_name": source["file_name"],
                "size_bytes": source["size_bytes"],
                "mtime_ns": source["mtime_ns"],
                "sha256": {"computed": False, "value": None, "algorithm": None},
            },
            "container": {
                "duration_ms": expected["container"]["duration_ms"],
                "format_names": ["Matroska"],
            },
            "track_summary": {"count": 2, "by_type": {"video": 1, "audio": 1}},
            "safety": {
                "source_access": "read-only",
                "upload_requested": False,
                "rewrite_requested": False,
                "source_stat_unchanged": True,
            },
        }
        track_map = {
            "schema_version": "valorant-vod-track-map.v1",
            "source_id": "vod-1234567890abcdef",
            "mapping_status": "UNVERIFIED",
            "tracks": [
                {"track_id": "0", "type": "video", "semantic_role": {"status": "UNVERIFIED"}},
                {"track_id": "1", "type": "audio", "semantic_role": {"status": "UNVERIFIED"}},
            ],
        }
        source_result = validator.validate_source_manifest(expected, source_manifest)
        track_result = validator.validate_track_map(expected, track_map)
        self.assertTrue(source_result.ok, source_result.errors)
        self.assertTrue(track_result.ok, track_result.errors)


if __name__ == "__main__":
    unittest.main()
