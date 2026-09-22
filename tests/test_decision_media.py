"""Synthetic local attempt-state tests; no provider or gameplay evaluation."""
from __future__ import annotations

from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

import test_analysis_runtime as fixtures
from test_decision_runtime import case_fixture
from valorant_analysis.contracts import AnalysisError, read_json, write_json
from valorant_analysis.decision_media import execute_evidence
from valorant_analysis.decision_runtime import request_evidence, submit_case


class DecisionMediaTests(unittest.TestCase):
    setUp = fixtures.AnalysisRuntimeTests.setUp
    tearDown = fixtures.AnalysisRuntimeTests.tearDown
    evidence = fixtures.AnalysisRuntimeTests.evidence
    stamp = fixtures.AnalysisRuntimeTests.stamp
    packet = fixtures.AnalysisRuntimeTests.packet

    def question(self, **changes):
        self.packet()
        submit_case(self.run, case_fixture(), self.root)
        request = {"request_id": "media-question", "case_id": "case-1", "event_id": "event-1",
                   "source_id": "pov", "window_ms": [500, 1500], "modality": "VISUAL",
                   "sampling": "DENSE", "page_size": 2, "purpose": "VERIFY_OBSERVATION",
                   "question": "Read the synthetic sampled cue.", "observation_ids": ["obs-1"],
                   "explanation_ids": []}
        request.update(changes)
        return request_evidence(self.run, request, self.root)

    def assert_hold(self, code, operation):
        with self.assertRaises(AnalysisError) as caught:
            operation()
        self.assertEqual(caught.exception.code, code)

    def test_unregistered_question_cannot_execute_or_spend_budget(self):
        with patch("valorant_analysis.case_api._media_command") as command:
            self.assert_hold("HOLD_DANGLING_REFERENCE", lambda: execute_evidence(
                self.run, "missing", self.root, video_stream_index=0))
            command.assert_not_called()
        self.assertFalse((self.run.parent / "decision-media").exists())

    def test_audio_is_specific_hold_before_any_attempt(self):
        self.question(modality="AUDIO")
        with patch("valorant_analysis.case_api._media_command") as command:
            self.assert_hold("HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0))
            command.assert_not_called()
        self.assertFalse((self.run.parent / "decision-media").exists())

    def test_unknown_attempt_cannot_retry(self):
        self.question()
        attempt = self.run.parent / "decision-media/media-question/execution.json"
        write_json(attempt, {"state": "IN_FLIGHT", "request_id": "media-question"})
        with patch("valorant_analysis.case_api._media_command") as command:
            self.assert_hold("HOLD_MEDIA_OUTCOME_UNKNOWN", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0))
            command.assert_not_called()
        self.assertEqual(read_json(attempt)["state"], "IN_FLIGHT")

    def test_timeout_is_durable_unknown_and_never_automatic_retry(self):
        self.question()
        with patch("valorant_analysis.case_api._media_command",
                   side_effect=subprocess.TimeoutExpired("synthetic probe", 300)) as command:
            self.assert_hold("HOLD_MEDIA_OUTCOME_UNKNOWN", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0))
            self.assertEqual(command.call_count, 1)
            self.assert_hold("HOLD_MEDIA_OUTCOME_UNKNOWN", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0))
            self.assertEqual(command.call_count, 1)
        attempt = read_json(self.run.parent / "decision-media/media-question/execution.json")
        self.assertEqual(attempt["state"], "OUTCOME_UNKNOWN")
        self.assertFalse(attempt["network_used"])

    def test_missing_attempt_receipt_does_not_retry_existing_derivatives(self):
        self.question()
        leftover = self.run.parent / "decision-media/media-question/media/existing.json"
        write_json(leftover, {"state": "UNKNOWN"})
        with patch("valorant_analysis.case_api._media_command") as command:
            self.assert_hold("HOLD_MEDIA_OUTCOME_UNKNOWN", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0))
            command.assert_not_called()

    def test_failed_attempt_reuses_only_registered_result_and_same_config(self):
        self.question()
        with patch("valorant_analysis.case_api._media_command",
                   side_effect=AnalysisError("HOLD_MEDIA_RUNTIME", "Synthetic tool unavailable")) as command:
            result = execute_evidence(self.run, "media-question", self.root, video_stream_index=0)
            self.assertEqual(result["status"], "HOLD")
            self.assertIn("HOLD_MEDIA_RUNTIME", result["reason"])
            self.assertEqual(result, execute_evidence(self.run, "media-question", self.root, video_stream_index=0))
            self.assertEqual(command.call_count, 1)
            self.assert_hold("HOLD_MEDIA_ATTEMPT_CHANGED", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0, sampling_fps=8))
            self.assert_hold("HOLD_MEDIA_ATTEMPT_CHANGED", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0, tools={"ffmpeg": str(self.root / "different-tool")}))
            attempt_path = self.run.parent / "decision-media/media-question/execution.json"
            attempt = read_json(attempt_path)
            attempt["result"]["reason"] = "Unregistered changed receipt"
            write_json(attempt_path, attempt)
            self.assert_hold("HOLD_MEDIA_ATTEMPT_CHANGED", lambda: execute_evidence(
                self.run, "media-question", self.root, video_stream_index=0))
            self.assertEqual(command.call_count, 1)


if __name__ == "__main__":
    unittest.main()
