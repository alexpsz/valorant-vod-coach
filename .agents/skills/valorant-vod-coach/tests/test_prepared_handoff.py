"""Frozen A -> manual B integration using tiny synthetic stat-only sources."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from valorant_prep.contracts import default_context, fingerprint
from valorant_prep.handoff import freeze_handoff

SPEC = importlib.util.spec_from_file_location("consume_prepared_handoff", Path(__file__).resolve().parents[1] / "scripts/consume_handoff.py")
adapter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(adapter)


class PreparedHandoffTests(unittest.TestCase):
    def setUp(self):
        # All synthetic inputs and outputs remain under ignored work; no user VOD.
        self.base = ROOT / "work/vod-runs" / ("skill-handoff-test-" + uuid.uuid4().hex)
        self.project = self.base / "project"
        skill = self.project / ".agents/skills/valorant-vod-coach/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("Synthetic skill entry only", encoding="utf-8")
        template = self.project / "docs/design/templates/agent-analysis-handoff.prompt.md"
        template.parent.mkdir(parents=True)
        template.write_text("# fixture\n---\nRead {{HANDOFF_PATH}} at {{HANDOFF_REVISION}}.", encoding="utf-8")
        source = self.base / "synthetic-source.mkv"
        source.write_bytes(b"Stat-only synthetic fixture, not video.")
        self.source = source
        self.source_stat = fingerprint(source)
        context = default_context()
        context["map"] = {"id": "custom", "label": "Test map", "status": "USER_DECLARED"}
        context["initial_side"] = "ATTACK"
        context["recording_start_state"]["pov"] = {"phase": "SECOND_HALF", "side": "DEFENSE"}
        self.draft = {
            "draft_id": "prep-test", "revision": 3, "context": context,
            "sources": [{"source_id": "source-test", "role": "pov", "path": str(source), "fingerprint": self.source_stat, "duration_ms": 1000, "streams": []}],
            "processing": {"status": "WITH_GAPS", "stage": "audio", "gaps": [{"code": "ASR_MODEL_UNAVAILABLE"}]},
            "segments": [], "annotations": [], "speaker_map": {"revision": 3, "policy": {"acceptance_status": "UNVALIDATED"}, "assignments": [], "counts": {}},
        }
        submission = freeze_handoff(self.project, self.project / "work/vod-runs/prep-test", self.draft)
        self.path = Path(submission["handoff_path"])

    def test_exact_frozen_degraded_context_reused_without_video_index(self):
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.path.parent.iterdir() if p.is_file()}
        result = adapter.consume_handoff(self.path, self.project)
        self.assertEqual("PASS", result["status"], result)
        self.assertFalse(result["analysis_started_by_adapter"])
        self.assertEqual("NOT_STARTED", result["analysis_status"])
        self.assertEqual(3, result["revision"])
        self.assertEqual(self.draft["context"], result["snapshots"]["match-context"])
        self.assertIn({"code": "ASR_MODEL_UNAVAILABLE"}, result["coverage_and_gaps"]["gaps"])
        self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before})
        self.assertEqual(self.source_stat, fingerprint(self.source))

    def test_snapshot_tamper_does_not_fall_back_to_latest(self):
        target = self.path.parent / "match-context.json"
        target.write_text("{}", encoding="utf-8")
        result = adapter.consume_handoff(self.path, self.project)
        self.assertEqual("HOLD_INVALID_HANDOFF", result["status"])
        self.assertNotIn("analysis_started_by_adapter", result)

    def test_mixed_revision_manifest_is_rejected_even_with_matching_marker(self):
        manifest = json.loads(self.path.read_text(encoding="utf-8"))
        manifest["prepared_artifacts"]["speaker-map"]["revision"] += 1
        self.path.write_text(json.dumps(manifest), encoding="utf-8")
        marker = self.path.parent / "COMPLETE.json"
        marker.write_text(json.dumps({"submission_id": manifest["submission_id"], "manifest_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest()}), encoding="utf-8")
        self.assertEqual("HOLD_INVALID_HANDOFF", adapter.consume_handoff(self.path, self.project)["status"])

    def test_unreadable_path_returns_hold(self):
        self.assertEqual("HOLD_INVALID_HANDOFF", adapter.consume_handoff(self.path.parent / "missing.json", self.project)["status"])


if __name__ == "__main__":
    unittest.main()
