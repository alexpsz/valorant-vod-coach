from __future__ import annotations

import copy
import importlib.util
import json
import unittest
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = SKILL_ROOT / "scripts" / "render_report.py"
SPEC = importlib.util.spec_from_file_location("valorant_render_report", MODULE_PATH)
assert SPEC and SPEC.loader
render_report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(render_report)


def make_review() -> dict:
    duration = 600_000
    event_keys = {1: 60_000, 2: 120_000, 3: 180_000, 4: 65_000, 5: 300_000, 6: 360_000, 7: 420_000, 8: 480_000}
    event_rounds = {1: 1, 2: 2, 3: 3, 4: 1, 5: 5, 6: 6, 7: 7, 8: 8}
    evidence = []
    for index in range(1, 9):
        key = event_keys[index]
        evidence.append(
            {
                "evidence_id": f"ev-{index}",
                "vod_id": "vod-fixture",
                "round_ref": f"round-{event_rounds[index]}",
                "kind": "AUDIO_SEGMENT" if index == 3 else "VIDEO_WINDOW",
                "source_time": {"start_ms": key - 2_000, "key_ms": key, "end_ms": key + 2_000},
                "stream_index": 1 if index == 3 else 0,
                "artifact": f"evidence/ev-{index}.bin",
                "description": f"虚构证据 {index}，只用于合同测试。",
                "integrity_status": "REFERENCE_ONLY",
                "sha256": None,
            }
        )
    evidence.append(
        {
            "evidence_id": "ev-3-video",
            "vod_id": "vod-fixture",
            "round_ref": "round-3",
            "kind": "VIDEO_WINDOW",
            "source_time": {"start_ms": 178_000, "key_ms": 180_500, "end_ms": 182_000},
            "stream_index": 0,
            "artifact": "evidence/ev-3-video.bin",
            "description": "虚构的报点后转向画面。",
            "integrity_status": "REFERENCE_ONLY",
            "sha256": None,
        }
    )

    rounds = []
    for index in range(1, 9):
        coverage = "ASSESSED" if index in {1, 2, 3, 5, 6} else ("NOT_ASSESSED" if index == 7 else "PARTIALLY_ASSESSED")
        rounds.append(
            {
                "round_id": f"round-{index}",
                "round_number": index,
                "side": "ATTACK" if index <= 4 else "DEFENSE",
                "time": {"start_ms": index * 60_000 - 10_000, "key_ms": index * 60_000, "end_ms": index * 60_000 + 10_000},
                "outcome": "UNKNOWN",
                "coverage_status": coverage,
                "evidence_refs": [f"ev-{index}"] if coverage == "ASSESSED" else [],
                "notes": "虚构回合账本。",
            }
        )

    candidates = []
    for index in range(1, 9):
        disposition = "SELECTED" if index <= 6 else ("EXCLUDED" if index == 7 else "DEFERRED")
        key = event_keys[index]
        round_number = event_rounds[index]
        candidates.append(
            {
                "candidate_id": f"candidate-{index}",
                "round_ref": f"round-{round_number}",
                "time": {"start_ms": key - 2_000, "key_ms": key, "end_ms": key + 2_000},
                "trigger_types": ["MANUAL"],
                "trigger_evidence_refs": [f"ev-{index}"],
                "selection_status": disposition,
                "selection_reason": f"虚构的 {disposition} 原因。",
            }
        )

    windows = []
    for index in range(1, 7):
        native = index == 2
        key = event_keys[index]
        round_number = event_rounds[index]
        refs = [f"ev-{index}"] + (["ev-3-video"] if index == 3 else [])
        windows.append(
            {
                "window_id": f"window-{index}",
                "vod_id": "vod-fixture",
                "candidate_ref": f"candidate-{index}",
                "round_ref": f"round-{round_number}",
                "time": {"start_ms": key - 2_000, "key_ms": key, "end_ms": key + 2_000},
                "purpose": "MECHANICS" if native else ("COMMUNICATION" if index == 3 else "CONTEXT"),
                "coverage_status": "ASSESSED",
                "sampling": {"mode": "NATIVE_FRAMES" if native else "DENSE", "fps": 60 if native else 8},
                "evidence_refs": refs,
                "notes": "虚构密集窗。",
            }
        )

    lanes = [
        "ENGAGEMENT_GEOMETRY",
        "FIRE_DISCIPLINE",
        "COMMS_CHAIN",
        "POST_KILL_RESET",
        "TRADE_NETWORK",
        "HEALTH_RESOURCE_MANAGEMENT",
    ]
    events = []
    for index, lane in enumerate(lanes, 1):
        key = event_keys[index]
        round_number = event_rounds[index]
        refs = [f"ev-{index}"] + (["ev-3-video"] if index == 3 else [])
        events.append(
            {
                "event_id": f"event-{index}",
                "vod_id": "vod-fixture",
                "candidate_ref": f"candidate-{index}",
                "window_refs": [f"window-{index}"],
                "title": f"虚构事件 {index}",
                "round_ref": f"round-{round_number}",
                "round_number": round_number,
                "time": {"start_ms": key - 2_000, "key_ms": key, "end_ms": key + 2_000},
                "lane": lane,
                "claim_status": "INFERRED",
                "confidence": "MEDIUM",
                "mechanics_basis": "NATIVE_FRAMES" if lane == "FIRE_DISCIPLINE" else "NOT_APPLICABLE",
                "observation": f"画面直接支持的虚构观察 {index}。",
                "interpretation": f"由观察推出的虚构解释 {index}。",
                "alternative_explanation": "第一视角外仍可能存在其他原因。",
                "counterfactual_or_next_action": "下一次相同机会先保留掩体或确认信息。",
                "decision_quality": "MIXED",
                "execution_quality": "MIXED",
                "outcome": "UNRATED",
                "evidence_refs": refs,
            }
        )

    rubric = {}
    for key in render_report.RUBRIC_LABELS:
        rubric[key] = {
            "coverage_status": "ASSESSED" if key in {"engagement_geometry", "fire_discipline", "trade_network"} else "NOT_ASSESSED",
            "rating": "MIXED" if key in {"engagement_geometry", "fire_discipline", "trade_network"} else "INSUFFICIENT_EVIDENCE",
            "summary": "虚构量表摘要。",
            "evidence_refs": ["ev-1"] if key in {"engagement_geometry", "fire_discipline", "trade_network"} else [],
        }

    return {
        "schema_version": "1.0.0",
        "review_id": "review-fixture-v1",
        "title": "VALORANT 第一视角复盘（合同测试）",
        "language": "zh-CN",
        "report_profile": "daily-review",
        "generated_at": "2026-09-05T03:00:00+10:00",
        "source": {
            "vod_id": "vod-fixture",
            "source_path": str((Path.cwd().resolve().parent / "fixture.mkv")),
            "file_name": "fixture.mkv",
            "duration_ms": duration,
            "perspective": "FIRST_PERSON",
            "recording_type": "FULL_MATCH",
            "video": {"width": 1920, "height": 1080, "fps_num": 60, "fps_den": 1},
            "audio": {"mode": "SINGLE_MIXED", "stream_count": 1, "track_mapping_status": "CONFIRMED_MIX", "speaker_attribution": "UNKNOWN"},
        },
        "method": {"coarse_interval_ms": 1000, "dense_window_fps": 8, "native_fps_mechanics_used": True, "window_pre_ms": 12000, "window_post_ms": 5000, "notes": ["全局粗覆盖后选择密集窗。"]},
        "coverage_summary": {"coverage_status": "PARTIALLY_ASSESSED", "coarse_expected_nodes": 601, "coarse_observed_nodes": 601, "candidate_event_count": 8, "review_set_count": 6, "evidence_window_count": 6, "event_card_count": 6, "assessed_round_count": 5, "not_assessed_round_count": 1, "notes": ["第四与第八回合仅部分评估。"]},
        "round_ledger": rounds,
        "candidate_events": candidates,
        "review_set": {"review_set_id": "review-set-v1", "selection_policy": "冻结后覆盖六种分析域，并保留排除与延后候选。", "coverage_status": "PARTIALLY_ASSESSED", "selected_candidate_refs": [f"candidate-{i}" for i in range(1, 7)], "excluded_candidate_refs": ["candidate-7"], "deferred_candidate_refs": ["candidate-8"], "frozen_config_fingerprint": "fixture-config-v1"},
        "evidence_windows": windows,
        "evidence_boundaries": [
            {"code": "FIRST_PERSON_ONLY", "status": "UNVERIFIED", "detail": "屏外敌我位置与意图不可验证。"},
            {"code": "SINGLE_MIXED_AUDIO", "status": "UNVERIFIED", "detail": "说话者身份未知。"},
        ],
        "executive_summary": {"outcome": "纯虚构结构样例，不代表真实赛果。", "main_takeaway": "所有结论都引用稳定 evidence id。", "evidence_refs": ["ev-1", "ev-2"]},
        "strengths": [{"strength_id": "strength-1", "title": "可见复位动作", "status": "INFERRED", "confidence": "MEDIUM", "summary": "两个窗口出现向掩体侧复位。", "evidence_refs": ["ev-1", "ev-4"], "alternative_explanation": "视角移动也可能是重新搜点。"}],
        "patterns": [
            {"pattern_id": "pattern-1", "rank": 1, "priority": "P1", "title": "掩体余量偏小", "status": "INFERRED", "confidence": "MEDIUM", "summary": "三个机会中两次支持、一次反例。", "opportunity_definition": "所有已评估的首次可见接触事件。", "opportunity_refs": ["event-1", "event-2", "event-4"], "support_refs": ["event-1", "event-2"], "counterexample_refs": ["event-4"], "counterexample_search": "检查冻结复盘集中的全部首次接触。", "evidence_refs": ["ev-1", "ev-2", "ev-4"], "why_it_matters": "影响撤回时间。", "alternative_explanation": "屏外技能可能迫使站位。", "next_action": "首接触前保留半个身位掩体。"},
            {"pattern_id": "pattern-2", "rank": 2, "priority": "P2", "title": "信息响应链不清晰", "status": "INFERRED", "confidence": "LOW", "summary": "三个机会中两次支持、一次反例。", "opportunity_definition": "冻结复盘集中含可听或可见新信息的事件。", "opportunity_refs": ["event-3", "event-5", "event-6"], "support_refs": ["event-3", "event-5"], "counterexample_refs": ["event-6"], "counterexample_search": "检查冻结复盘集中的全部新信息事件。", "evidence_refs": ["ev-3", "ev-3-video", "ev-5", "ev-6"], "why_it_matters": "影响同步行为。", "alternative_explanation": "混合音轨可能漏录更早报点。", "next_action": "收到关键报点后短词复述。"},
        ],
        "training_tasks": [
            {"task_id": "task-1", "rank": 1, "title": "掩体复位", "linked_pattern_ids": ["pattern-1"], "linked_event_ids": [], "objective": "保留可撤回性。", "procedure": ["短点射后遮蔽。", "确认威胁后再探。"], "success_metric": "20 次中至少 16 次完成遮蔽。", "dosage": "排位前五分钟。", "stop_or_upgrade_rule": "连续两天达标后加入第二目标。"},
            {"task_id": "task-2", "rank": 2, "title": "信息复述", "linked_pattern_ids": ["pattern-2"], "linked_event_ids": ["event-3"], "objective": "让报点与动作可核对。", "procedure": ["用不超过四字复述。", "只执行一个明确动作。"], "success_metric": "抽查十次至少八次对应可见动作。", "dosage": "接下来两局。", "stop_or_upgrade_rule": "达标后加入时间信息。"},
        ],
        "events": events,
        "communications": [
            {"chain_id": "chain-1", "event_id": "event-3", "information": {"status": "UNVERIFIED", "at_ms": None, "description": "信息来源未知。", "evidence_refs": []}, "call": {"status": "OBSERVED", "at_ms": 180000, "description": "混合音轨可听到位置报点。", "evidence_refs": ["ev-3"]}, "response": {"status": "OBSERVED", "at_ms": 180500, "description": "第一视角随后转向。", "evidence_refs": ["ev-3-video"]}, "speaker_label": "unknown", "speaker_attribution_basis": "UNKNOWN", "assessment": "转向可能响应报点。", "claim_status": "INFERRED", "confidence": "LOW", "alternative_explanation": "小地图也可能触发转向。"}
        ],
        "rubric_summary": rubric,
        "score_progression": [],
        "unresolved_questions": ["没有赛后回放，屏外枪线不可验证。"],
        "evidence_index": evidence,
        "reproducibility": {"source_fingerprint": "fixture-source", "config_fingerprint": "fixture-config-v1", "tool_versions": [{"name": "render_report.py", "version": "1.0.0"}], "artifacts": []},
    }


class ReportContractTests(unittest.TestCase):
    def assert_invalid(self, review: dict) -> None:
        with self.assertRaises(render_report.ReviewValidationError):
            render_report.validate_review(review)

    def test_valid_daily_and_deterministic_render(self) -> None:
        review = make_review()
        render_report.validate_review(review)
        first = render_report.render_markdown(copy.deepcopy(review), "daily-review")
        second = render_report.render_markdown(json.loads(json.dumps(review, sort_keys=True)), "daily-review")
        self.assertEqual(first, second)
        self.assertNotIn("{{", first)
        self.assertIn("机会 / 支持 / 反例：3 / 2 / 1", first)
        self.assertIn("`NOT_ASSESSED`", first)

    def test_valid_deep_dive_render(self) -> None:
        review = make_review()
        review["report_profile"] = "deep-dive"
        rendered = render_report.render_markdown(review)
        self.assertIn("回合账本", rendered)
        self.assertIn("候选与冻结复盘集", rendered)
        self.assertIn("比分链未建立", rendered)

    def test_profile_override_is_forbidden(self) -> None:
        review = make_review()
        with self.assertRaises(render_report.ReviewValidationError):
            render_report.render_markdown(review, "deep-dive")

    def test_stdlib_schema_enforcer_accepts_fixture_without_external_dependency(self) -> None:
        schema = json.loads((SKILL_ROOT / "schemas" / "review.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        render_report.validate_review(make_review())

    def test_missing_and_additional_schema_fields_fail_without_jsonschema(self) -> None:
        review = make_review()
        del review["events"][0]["observation"]
        self.assert_invalid(review)
        review = make_review()
        review["events"][0]["unsupported_field"] = "must fail"
        self.assert_invalid(review)

    def test_daily_requires_six_to_twelve_events_and_two_tasks(self) -> None:
        review = make_review()
        review["events"] = review["events"][:5]
        review["coverage_summary"]["event_card_count"] = 5
        self.assert_invalid(review)
        review = make_review()
        review["training_tasks"] = review["training_tasks"][:1]
        self.assert_invalid(review)

    def test_coverage_counts_must_match_ledgers(self) -> None:
        review = make_review()
        review["coverage_summary"]["candidate_event_count"] = 99
        self.assert_invalid(review)

    def test_review_set_must_partition_all_candidates(self) -> None:
        review = make_review()
        review["review_set"]["deferred_candidate_refs"] = []
        self.assert_invalid(review)

    def test_selected_candidate_requires_assessed_window(self) -> None:
        review = make_review()
        review["evidence_windows"][0]["coverage_status"] = "NOT_ASSESSED"
        review["evidence_windows"][0]["evidence_refs"] = []
        self.assert_invalid(review)

    def test_pattern_needs_denominator_two_supports_and_disjoint_counterexamples(self) -> None:
        review = make_review()
        review["patterns"][0]["support_refs"] = ["event-1"]
        self.assert_invalid(review)
        review = make_review()
        review["patterns"][0]["counterexample_refs"] = ["event-1"]
        self.assert_invalid(review)
        review = make_review()
        review["patterns"][0]["opportunity_refs"] = ["event-1", "event-4"]
        self.assert_invalid(review)

    def test_pattern_supports_must_span_two_known_rounds(self) -> None:
        review = make_review()
        review["patterns"][0]["support_refs"] = ["event-1", "event-4"]
        review["patterns"][0]["counterexample_refs"] = ["event-2"]
        self.assert_invalid(review)

    def test_empty_counterexample_list_requires_explicit_search_result(self) -> None:
        review = make_review()
        review["patterns"][0]["counterexample_refs"] = []
        review["patterns"][0]["counterexample_search"] = "检查过了。"
        self.assert_invalid(review)
        review["patterns"][0]["counterexample_search"] = "NONE_FOUND_IN_FROZEN_UNIVERSE: 已检查三个冻结机会。"
        render_report.validate_review(review)

    def test_single_mix_cannot_guess_speaker_or_separate_track(self) -> None:
        review = make_review()
        review["communications"][0]["speaker_label"] = "队友甲"
        self.assert_invalid(review)
        review = make_review()
        review["communications"][0]["speaker_attribution_basis"] = "SEPARATE_TRACK"
        self.assert_invalid(review)

    def test_coarse_sampling_cannot_assert_fire_mechanics(self) -> None:
        review = make_review()
        review["events"][1]["mechanics_basis"] = "COARSE_ONLY"
        self.assert_invalid(review)

    def test_dangling_reference_and_out_of_range_time_fail(self) -> None:
        review = make_review()
        review["events"][0]["evidence_refs"] = ["missing"]
        self.assert_invalid(review)
        review = make_review()
        review["events"][0]["time"]["end_ms"] = 600001
        self.assert_invalid(review)

    def test_critical_enum_values_are_enforced_by_stdlib_validator(self) -> None:
        mutations = [
            ("audio mode", lambda item: item["source"]["audio"].__setitem__("mode", "MAYBE")),
            ("audio mapping", lambda item: item["source"]["audio"].__setitem__("track_mapping_status", "GUESSED")),
            ("lane", lambda item: item["events"][0].__setitem__("lane", "AIM_MAGIC")),
            ("mechanics basis", lambda item: item["events"][0].__setitem__("mechanics_basis", "PIXEL_GUESS")),
            ("decision quality", lambda item: item["events"][0].__setitem__("decision_quality", "PERFECT")),
            ("event status", lambda item: item["events"][0].__setitem__("claim_status", "NOT_ASSESSED")),
            ("pattern status", lambda item: item["patterns"][0].__setitem__("status", "OBSERVED")),
            ("pattern priority", lambda item: item["patterns"][0].__setitem__("priority", "P0")),
            ("rubric rating", lambda item: item["rubric_summary"]["engagement_geometry"].__setitem__("rating", "ELITE")),
            ("coverage status", lambda item: item["rubric_summary"]["engagement_geometry"].__setitem__("coverage_status", "UNVERIFIED")),
            ("window purpose", lambda item: item["evidence_windows"][0].__setitem__("purpose", "HIGHLIGHT")),
            ("sampling mode", lambda item: item["evidence_windows"][0]["sampling"].__setitem__("mode", "PIXELS")),
            ("speaker basis", lambda item: item["communications"][0].__setitem__("speaker_attribution_basis", "VOICE_GUESS")),
        ]
        for label, mutate in mutations:
            with self.subTest(label=label):
                review = make_review()
                mutate(review)
                self.assert_invalid(review)

    def test_source_round_and_time_alignment_are_enforced(self) -> None:
        review = make_review()
        review["evidence_index"][0]["vod_id"] = "other-vod"
        self.assert_invalid(review)

        review = make_review()
        review["evidence_windows"][0]["vod_id"] = "other-vod"
        self.assert_invalid(review)

        review = make_review()
        review["events"][0]["round_ref"] = "round-2"
        review["events"][0]["round_number"] = 2
        self.assert_invalid(review)

        review = make_review()
        review["evidence_windows"][0]["time"] = {"start_ms": 68_000, "key_ms": 69_000, "end_ms": 70_000}
        self.assert_invalid(review)

        review = make_review()
        review["events"][0]["time"] = {"start_ms": 68_000, "key_ms": 69_000, "end_ms": 70_000}
        self.assert_invalid(review)

    def test_output_path_gate_allows_only_project_work_vod_runs(self) -> None:
        review = make_review()
        project_root = SKILL_ROOT.parents[2]
        allowed = project_root / "work" / "vod-runs" / "fixture" / "review.md"
        resolved = render_report.validate_output_path(review, allowed, project_root=project_root)
        self.assertEqual(resolved, allowed.resolve(strict=False))
        inferred = render_report.validate_output_path(
            review,
            allowed,
            input_path=project_root / "work" / "vod-runs" / "fixture" / "review.json",
        )
        self.assertEqual(inferred, allowed.resolve(strict=False))

        with self.assertRaises(render_report.OutputPathHold):
            render_report.validate_output_path(review, project_root / "outputs" / "review.md", project_root=project_root)

        collision = make_review()
        collision["source"]["source_path"] = str(allowed.resolve(strict=False))
        with self.assertRaises(render_report.OutputPathHold):
            render_report.validate_output_path(collision, allowed, project_root=project_root)


if __name__ == "__main__":
    unittest.main()
