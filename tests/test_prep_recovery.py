"""Regression checks for revoked projections, anchor rebinding and worker setup."""
from __future__ import annotations

import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import test_prep_flow as flow


class RecoveryTests(flow.PrepTests):
    def test_identity_edit_atomically_replaces_old_judgments_preserving_text(self):
        d = self.with_segment()
        def annotate(action, **values):
            nonlocal d
            d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"],
                "segment_id": "old-id", "action": action, **values})
        annotate("CORRECT_TEXT", text_corrected="保留文字纠错")
        annotate("GAME_VOICE")
        annotate("UNKNOWN")
        annotate("CONFIRM_SINGLE_SPEAKER", participant_id="ally-01", replace_identity=True)
        self.assertEqual(d["speaker_map"]["assignments"][0]["participant_id"], "ally-01")
        annotate("CONFIRM_SINGLE_SPEAKER", participant_id="ally-02", replace_identity=True)
        row = d["speaker_map"]["assignments"][0]
        self.assertEqual(row["identity_state"], "USER_CONFIRMED_ANCHOR")
        self.assertEqual(row["participant_id"], "ally-02")
        self.assertEqual(row["text_corrected"], "保留文字纠错")
        self.assertEqual(len(d["annotations"]), 5)
        self.assertEqual(d["annotations"][-1]["supersedes"], [d["annotations"][-2]["annotation_id"]])

    def test_interrupted_attempt_keeps_context_and_artifacts(self):
        d = self.registered()
        d["processing"] = {"status": "PROCESSING", "stage": "diarization", "attempt_id": "attempt-test"}
        self.store._save(d)
        artifact = self.store.directory(d["draft_id"]) / "asr-raw.json"
        artifact.write_text('["preserved"]', encoding="utf-8")
        recovered = flow.PrepStore(self.root)
        try:
            current = recovered.get(d["draft_id"])
            self.assertEqual(current["processing"]["stage"], "interrupted")
            self.assertEqual(current["processing"]["interrupted_attempt_id"], "attempt-test")
            self.assertEqual(current["processing"]["last_stage"], "diarization")
            self.assertEqual(current["context"], d["context"])
            self.assertEqual(artifact.read_text(encoding="utf-8"), '["preserved"]')
        finally:
            recovered.close()

    def test_named_draft_and_audio_selection_survive_reload(self):
        d = self.registered()
        selection = {"source_id": d["sources"][0]["source_id"], "stream_index": 2}
        updated = self.store.update(d["draft_id"], {"expected_revision": d["revision"],
            "title": "天枢云阙 · 暮蝶复盘", "selected_streams": [selection]})
        self.assertEqual(self.store.get(d["draft_id"])["title"], "天枢云阙 · 暮蝶复盘")
        self.assertEqual(self.store.get(d["draft_id"])["selected_streams"], [selection])
        self.assertIn("天枢云阙 · 暮蝶复盘", [x["title"] for x in self.store.list_drafts()])
        with self.assertRaises(flow.PrepError):
            self.store.update(d["draft_id"], {"expected_revision": updated["revision"], "title": " "})
        self.assertEqual(self.store.get(d["draft_id"])["revision"], updated["revision"])
        cleared = self.store.update(d["draft_id"], {"expected_revision": updated["revision"], "sources": []})
        self.assertEqual(cleared["selected_streams"], [])

    def test_legacy_title_is_readable_without_modifying_stored_bytes(self):
        d = self.store.create()
        del d["title"]
        del d["selected_streams"]
        self.store._save(d)
        path = self.store.directory(d["draft_id"]) / "draft.json"
        before = path.read_bytes()
        self.assertTrue(self.store.get(d["draft_id"])["title"].startswith("未命名复盘"))
        self.assertEqual(before, path.read_bytes())

    # Reuse the controlled fixture without rerunning the parent test methods.
    def with_segment(self):
        d = self.registered()
        source = d["sources"][0]
        d["segments"] = [{"segment_id": "old-id", "source_id": source["source_id"], "stream_index": 1,
            "source_window_ms": [0, 1000], "source_fingerprint": source["fingerprint"], "evidence_version": "e1",
            "text_raw": "raw", "overlap": False, "quality": {"missing_source": False}}]
        self.store._map(d); self.store._save(d)
        return d

    def test_text_correction_revoke_projects_previous_active_text(self):
        d = self.with_segment()
        def correction(text):
            nonlocal d
            d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "old-id",
                "action": "CORRECT_TEXT", "text_corrected": text})
        correction("first")
        correction("second")
        d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "old-id",
            "action": "REVOKE", "supersedes": d["annotations"][-1]["annotation_id"]})
        self.assertEqual(d["segments"][0]["text_corrected"], "first")
        d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "old-id",
            "action": "REVOKE", "supersedes": d["annotations"][0]["annotation_id"]})
        self.assertNotIn("text_corrected", d["segments"][0])
        self.assertEqual(d["segments"][0]["text_raw"], "raw")

    def test_rebound_anchor_can_be_revoked_using_current_or_original_id(self):
        for requested_id in ("old-id", "new-id"):
            d = self.with_segment()
            d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "old-id",
                "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": "ally-01"})
            d["segments"][0]["segment_id"] = "new-id"
            d["revision"] += 1
            self.store._map(d); self.store._save(d)
            self.assertEqual(d["speaker_map"]["assignments"][0]["identity_state"], "USER_CONFIRMED_ANCHOR")
            d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": requested_id,
                "action": "REVOKE", "supersedes": d["annotations"][0]["annotation_id"]})
            self.assertEqual(d["speaker_map"]["assignments"][0]["identity_state"], "UNKNOWN")

    def test_output_setup_failure_exits_processing_with_gap(self):
        d = self.with_segment()
        d["processing"] = {"status": "PROCESSING", "stage": "queued"}
        self.store._save(d)
        original = Path.mkdir
        def fail_attempt(path, *args, **kwargs):
            if path.name == "failed-attempt":
                raise OSError("Controlled disk failure")
            return original(path, *args, **kwargs)
        with patch.object(Path, "mkdir", fail_attempt):
            self.store._run_audio(copy.deepcopy(d), [], "failed-attempt", d["revision"])
        result = self.store.get(d["draft_id"])
        self.assertEqual(result["processing"]["status"], "WITH_GAPS")
        self.assertIn("Controlled disk failure", result["processing"]["gaps"][0]["message"])
        self.assertEqual(len(result["segments"]), 1)

    def test_pause_preserves_labels_and_stale_worker_cannot_overwrite(self):
        d = self.with_segment()
        d = self.store.annotate(d["draft_id"], {"expected_revision": d["revision"], "segment_id": "old-id",
            "action": "CONFIRM_SINGLE_SPEAKER", "participant_id": "ally-01"})
        d["processing"] = {"status": "PROCESSING", "stage": "queued", "selections": []}
        self.store._save(d)
        paused = self.store.pause(d["draft_id"], {"expected_revision": d["revision"]})
        self.assertEqual(paused["processing"]["stage"], "paused")
        self.assertEqual(len(paused["annotations"]), 1)
        with patch("valorant_prep.store.subprocess.Popen") as launch:
            self.store._run_audio(d, [], "stale-attempt", d["revision"])
            launch.assert_not_called()
        self.assertEqual(self.store.get(d["draft_id"])["revision"], paused["revision"])

    def test_doctor_does_not_open_writer_or_recover_processing_drafts(self):
        from valorant_prep.__main__ import main
        from contextlib import redirect_stdout
        from io import StringIO
        d = self.with_segment()
        d["processing"] = {"status": "PROCESSING", "stage": "asr"}
        self.store._save(d)
        snapshot = (self.store.directory(d["draft_id"]) / "draft.json").read_bytes()
        with patch("valorant_prep.server.PrepStore", side_effect=AssertionError("Opened writer")), \
             patch("valorant_prep.server.LocalServer", side_effect=AssertionError("Opened socket")), \
             patch("valorant_prep.server.runtime_capabilities", return_value={"status": "AVAILABLE_UNTESTED"}), \
             redirect_stdout(StringIO()):
            self.assertEqual(main(["doctor"]), 0)
        self.assertEqual((self.store.directory(d["draft_id"]) / "draft.json").read_bytes(), snapshot)


# Inherited tests would only repeat identical checks; keep this suite bounded.
for _name in list(vars(flow.PrepTests)):
    if _name.startswith("test_"):
        setattr(RecoveryTests, _name, None)

if __name__ == "__main__":
    unittest.main()
