from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ledger_module = load("vod_round_ledger", "build_round_ledger.py")
candidate_module = load("vod_candidate_queue", "build_candidate_queue.py")
orchestrator_module = load("vod_coach_entry", "vod_coach.py")


class WorkflowToolTests(unittest.TestCase):
    def test_ledger_makes_gaps_explicit(self):
        rows = ledger_module.build_ledger(
            [
                {
                    "round_id": "r01",
                    "t_start_ms": 1000,
                    "t_end_ms": 2000,
                    "kind": "ROUND",
                    "boundary_status": "CONFIRMED",
                    "outcome_status": "UNKNOWN",
                    "evidence_refs": ["e1"],
                }
            ],
            0,
            3000,
        )
        self.assertEqual([row["kind"] for row in rows], ["UNASSIGNED", "ROUND", "UNASSIGNED"])
        self.assertEqual(rows[0]["t_start_ms"], 0)
        self.assertEqual(rows[-1]["t_end_ms"], 3000)

    def test_ledger_rejects_overlap(self):
        with self.assertRaises(ledger_module.LedgerError):
            ledger_module.build_ledger(
                [
                    {"round_id": "a", "t_start_ms": 0, "t_end_ms": 2000},
                    {"round_id": "b", "t_start_ms": 1000, "t_end_ms": 3000},
                ],
                0,
                4000,
            )

    def test_candidates_stay_unverified_and_get_controls(self):
        ledger = [
            {
                "round_id": f"r{i:02d}",
                "t_start_ms": i * 1000,
                "t_end_ms": (i + 1) * 1000,
                "kind": "ROUND",
            }
            for i in range(8)
        ]
        provided = [
            {
                "candidate_id": "manual-1",
                "anchor_ms": 1500,
                "candidate_type": "USER_MARKER",
                "discovery_method": "MANUAL_USER_MARKER",
                "source_refs": ["r01"],
            }
        ]
        rows = candidate_module.build_queue(ledger, provided, minimum_controls=4)
        manual = next(row for row in rows if row["candidate_id"] == "manual-1")
        self.assertEqual(manual["status"], "CANDIDATE_UNVERIFIED")
        self.assertGreaterEqual(
            len([row for row in rows if row["candidate_type"] == "LOW_SALIENCE_CONTROL"]),
            4,
        )

    def test_run_audit_refuses_unvalidated_publication(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("source-manifest.json", "track-map.json", "coarse-index.jsonl", "round-ledger.jsonl", "event-candidates.jsonl", "review-set.json", "event-windows.jsonl", "review.draft.json", "review.md"):
                (root / name).write_text("{}\n", encoding="utf-8")
            (root / "validation.json").write_text('{"ok":true}\n', encoding="utf-8")
            result = orchestrator_module.audit_run(root)
            self.assertNotEqual(result["state"], "REPORT_READY")
            self.assertTrue(result["errors"])

    def test_report_validation_and_acceptance_are_distinct_commands(self):
        self.assertNotIn("validate", orchestrator_module.STAGES)
        self.assertNotIn("render", orchestrator_module.STAGES)
        self.assertEqual(orchestrator_module.STAGES["acceptance"], "validate_run.py")

    def test_run_audit_stops_at_media_hold(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "source-manifest.json").write_text("{}\n", encoding="utf-8")
            (root / "track-map.json").write_text("{}\n", encoding="utf-8")
            (root / "capability-report.json").write_text(
                '{"status":"HOLD_MEDIA_RUNTIME"}\n', encoding="utf-8"
            )
            result = orchestrator_module.audit_run(root)
            self.assertEqual(result["state"], "HOLD_MEDIA_RUNTIME")

    def test_runtime_hold_has_priority_over_incomplete_probe(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "capability-report.json").write_text(
                '{"status":"HOLD_MEDIA_RUNTIME"}\n', encoding="utf-8"
            )
            result = orchestrator_module.audit_run(root)
            self.assertEqual(result["state"], "HOLD_MEDIA_RUNTIME")
            self.assertTrue(any("metadata probe did not complete" in item for item in result["errors"]))

    def test_init_records_profile_and_config_without_opening_payload(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.mkv"
            source.write_bytes(b"fixture")
            run_dir = root / "work" / "vod-runs" / "daily-001"
            created = orchestrator_module.initialize_run(
                root, run_dir, source, "daily-review"
            )
            self.assertEqual(created["status"], "PASS")
            manifest = json.loads((run_dir / "run-manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["profile"], "daily-review")
            self.assertFalse(manifest["source"]["payload_opened"])
            audit = orchestrator_module.audit_run(run_dir)
            self.assertEqual(audit["state"], "NEW")
            self.assertEqual(audit["profile"], "daily-review")

    def test_init_rejects_run_directory_outside_governed_root(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.mkv"
            source.write_bytes(b"fixture")
            outside = root / "work" / "other" / "daily-001"
            result = orchestrator_module.initialize_run(
                root, outside, source, "daily-review"
            )
            self.assertEqual(result["status"], "HOLD_OUTPUT_PATH")
            self.assertFalse(outside.exists())

    def test_ledger_and_candidate_clis_do_not_overwrite_external_target(self):
        import json
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            protected = root / "source.mkv"
            protected.write_bytes(b"immutable")
            segments = root / "segments.json"
            segments.write_text(
                json.dumps([{"round_id": "r1", "t_start_ms": 0, "t_end_ms": 1000}]),
                encoding="utf-8",
            )
            with mock.patch.object(
                sys, "argv",
                ["build_round_ledger.py", "--segments", str(segments), "--match-start-ms", "0", "--match-end-ms", "1000", "--output", str(protected), "--project-root", str(root)],
            ):
                self.assertEqual(ledger_module.main(), 2)
            ledger = root / "ledger.jsonl"
            ledger.write_text(
                '{"round_id":"r1","t_start_ms":0,"t_end_ms":1000,"kind":"ROUND"}\n',
                encoding="utf-8",
            )
            with mock.patch.object(
                sys, "argv",
                ["build_candidate_queue.py", "--ledger", str(ledger), "--output", str(protected), "--project-root", str(root)],
            ):
                self.assertEqual(candidate_module.main(), 2)
            self.assertEqual(protected.read_bytes(), b"immutable")


if __name__ == "__main__":
    unittest.main()
