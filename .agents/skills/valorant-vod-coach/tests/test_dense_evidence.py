from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = ROOT / ".agents" / "skills" / "valorant-vod-coach" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import extract_dense_evidence as dense
import probe_media


def request(source_id="fixture", fps=4, **changes):
    value = {"schema_version": dense.SCHEMA_REQUEST, "source_id": source_id,
             "include_audio": False, "video_stream_index": 0, "sampling_fps": fps,
             "events": [{"event_id": "R01-causal", "round_id": "R01",
                         "window_start_ms": 1000, "window_end_ms": 7000,
                         "reason": "synthetic temporal coverage fixture"}]}
    value.update(changes)
    return value


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


class RequestTests(unittest.TestCase):
    def test_long_causal_window_and_exact_explicit_budget(self):
        events, config = dense.validate_request(request(fps=8, max_frames=48), "fixture", 8000)
        self.assertEqual(config["requested_frame_count"], 48)
        self.assertEqual(events[0]["window_end_ms"], 7000)
        with self.assertRaisesRegex(dense.EvidenceError, "budget"):
            dense.validate_request(request(fps=8, max_frames=47), "fixture", 8000)

    def test_reject_unsafe_bounds_streams_formats_audio_and_filename_collisions(self):
        invalid = [{"sampling_fps": 5}, {"sampling_fps": True}, {"video_stream_index": None},
                   {"video_stream_index": True}, {"max_width": 1}, {"image_format": "webp"},
                   {"include_audio": "false"}, {"include_audio": True}]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(dense.EvidenceError):
                dense.validate_request(request(**changes), "fixture", 8000)
        for name in ("../escape", "CON", "R01."):
            value = request()
            value["events"][0]["event_id"] = name
            with self.assertRaises(dense.EvidenceError):
                dense.validate_request(value, "fixture", 8000)
        value = request()
        value["events"].append({**value["events"][0], "event_id": "r01-causal"})
        with self.assertRaises(dense.EvidenceError):
            dense.validate_request(value, "fixture", 8000)

    def test_duration_and_total_limits(self):
        value = request()
        value["events"][0].update(window_start_ms=0, window_end_ms=180001)
        with self.assertRaisesRegex(dense.EvidenceError, "window exceeds"):
            dense.validate_request(value, "fixture", 800000)
        value["events"] = [{**value["events"][0], "event_id": f"R{x}",
                            "window_end_ms": 180000} for x in range(4)]
        with self.assertRaisesRegex(dense.EvidenceError, "budget"):
            dense.validate_request(value, "fixture", 800000)

    def test_rational_vfr_reference_and_half_open_endpoint(self):
        values = [1000, 1070, 1249, 1250, 1321, 1530, 1780, 2000]
        self.assertEqual(dense.select_reference(values, Fraction(1, 1000), 1000, 2000, 4),
                         [(0, 1000), (1, 1250), (2, 1530), (3, 1780)])
        with self.assertRaisesRegex(dense.EvidenceError, "no frame"):
            dense.select_reference([1000, 1999], Fraction(1, 1000), 1000, 2000, 4)


class LocalFFmpegTests(unittest.TestCase):
    """Only generated short fixtures; no private/acceptance VOD is opened."""

    @classmethod
    def setUpClass(cls):
        cls.ffmpeg = os.environ.get("VALORANT_TEST_FFMPEG") or shutil.which("ffmpeg")
        cls.ffprobe = os.environ.get("VALORANT_TEST_FFPROBE") or shutil.which("ffprobe")
        if not cls.ffmpeg or not cls.ffprobe:
            raise unittest.SkipTest("SKIP_LOCAL_MEDIA_RUNTIME: set VALORANT_TEST_FFMPEG/FFPROBE")
        # Caller supplies an external ignored fixture directory. No generated
        # source is ever put inside this candidate's repository tree.
        fixture_base = os.environ.get("VALORANT_DENSE_FIXTURE_ROOT")
        if not fixture_base:
            raise unittest.SkipTest("SKIP_EXTERNAL_FIXTURE_ROOT: set VALORANT_DENSE_FIXTURE_ROOT")
        fixture_base = Path(fixture_base).resolve()
        if dense.native._path_is_within(fixture_base, ROOT):
            raise RuntimeError("Synthetic source fixtures must be outside this repository")
        if not all(part in fixture_base.parts for part in ("work", "vod-runs")):
            raise RuntimeError("Synthetic fixture base must be an ignored work/vod-runs directory")
        fixture_base.mkdir(parents=True, exist_ok=True)
        cls.fixtures = Path(tempfile.mkdtemp(prefix="dense-fixture-", dir=fixture_base))
        cls.sources = {}
        for kind, filtering in (("cfr", None), ("vfr", "select=not(eq(mod(n\\,7)\\,2))"),
                                ("offset", "setpts=PTS+7/TB"), ("mp4", None)):
            target = cls.fixtures / (f"{kind}.mp4" if kind == "mp4" else f"{kind}.mkv")
            command = [cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi",
                       "-i", "testsrc2=size=640x360:rate=30:duration=8"]
            if filtering:
                command += ["-vf", filtering]
            command += ["-c:v", "mpeg4", "-q:v", "2", "-g", "60", "-bf", "2",
                        "-fps_mode", "passthrough", "-threads", "1", "-n", str(target)]
            cls.run_command(command)
            cls.sources[kind] = target
        multitrack = cls.fixtures / "multitrack.mkv"
        cls.run_command([cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                         "-f", "lavfi", "-i", "color=c=red:size=160x120:rate=30:duration=8",
                         "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=8",
                         "-map", "0:v", "-map", "1:v", "-c:v", "ffv1", "-threads", "1",
                         "-n", str(multitrack)])
        cls.sources["multitrack"] = multitrack
        cls.initial_stats = {name: dense._stat_identity(path) for name, path in cls.sources.items()}

    @classmethod
    def run_command(cls, command):
        result = subprocess.run(command, shell=False, capture_output=True, timeout=60,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        if result.returncode:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
        return result

    @classmethod
    def tearDownClass(cls):
        # Keep immutable fixtures and inspectable local evidence until the
        # caller chooses to remove the ignored test run.
        for name, path in cls.sources.items():
            if dense._stat_identity(path) != cls.initial_stats[name]:
                raise AssertionError("Synthetic source was modified by extraction")

    def setUp(self):
        run_base = ROOT / "work" / "vod-runs"
        run_base.mkdir(parents=True, exist_ok=True)
        self.run = Path(tempfile.mkdtemp(prefix="dense-test-", dir=run_base))

    def prepare(self, kind="cfr", fps=4, **changes):
        source = self.sources[kind]
        probe_media.probe_source(source, self.run / "probe", project_root=ROOT,
                                 ffmpeg_path=self.ffmpeg, ffprobe_path=self.ffprobe)
        manifest = self.run / "probe" / "source-manifest.json"
        track_map = self.run / "probe" / "track-map.json"
        source_id = json.loads(manifest.read_text())["source"]["source_id"]
        req = self.run / "request.json"
        write_json(req, request(source_id, fps, **changes))
        return manifest, track_map, req

    def extract(self, inputs, name="output"):
        return dense.extract_dense_evidence(*inputs, self.run / name, project_root=ROOT,
                                            ffmpeg_path=self.ffmpeg, ffprobe_path=self.ffprobe,
                                            timeout_seconds=60)

    def rows(self, result):
        self.assertEqual(result["status"], "PASS", result)
        self.assertTrue(result["source_stat_unchanged"])
        return [json.loads(line) for line in Path(result["ledger_path"]).read_text().splitlines()]

    def test_cfr_jpeg_bounded_long_window_and_external_reference(self):
        inputs = self.prepare(max_width=320)
        result = self.extract(inputs)
        row = self.rows(result)[0]
        self.assertEqual(result["frame_count"], 24)
        self.assertEqual(row["producer_identity"]["producer"], "dense")
        self.assertEqual(row["producer_identity"]["tools"]["ffmpeg"]["file_fingerprint"],
                         dense.media_provenance.file_fingerprint(Path(self.ffmpeg)))
        self.assertEqual(row["extraction_identity"]["tools"], row["producer_identity"]["tools"])
        raw_reference = json.loads(self.run_command([
            self.ffprobe, "-v", "error", "-select_streams", "0", "-show_frames",
            "-show_entries", "frame=pts", "-of", "json", str(self.sources["cfr"])]).stdout)["frames"]
        # A separate full-fixture reference, not the adapter's bounded probe,
        # detects seek errors and lost B-frames at the requested boundaries.
        for index, asset in enumerate(row["assets"]):
            requested = 1000 + index * 250
            expected = next(frame["pts"] for frame in raw_reference if frame["pts"] >= requested)
            self.assertEqual(asset["actual_pts"], expected)
            self.assertEqual((asset["width"], asset["height"]), (320, 180))
            self.assertTrue(asset["resized"])
            self.assertTrue(asset["lossy"])
            self.assertFalse(asset["interpolated"])
            path = self.run / "output" / asset["path"]
            self.assertEqual(dense.native._sha256(path), asset["sha256"])

    def test_vfr_8fps_no_synthetic_grid_timestamps(self):
        result = self.extract(self.prepare("vfr", fps=8, max_width=None, image_format="png"))
        row = self.rows(result)[0]
        self.assertEqual(result["frame_count"], 48)
        self.assertTrue(any(a["actual_source_ms"] != a["requested_source_ms"] for a in row["assets"]))
        self.assertTrue(all(not a["resized"] and not a["lossy"] for a in row["assets"]))

    def test_nonzero_source_start_keeps_distinct_pts_and_source_ms(self):
        row = self.rows(self.extract(self.prepare("offset", fps=8)))[0]
        self.assertEqual(row["source_start_ms"], 7000)
        self.assertTrue(all(a["actual_pts_ms"] - a["actual_source_ms"] == 7000 for a in row["assets"]))
        self.assertEqual(row["assets"][0]["requested_source_ms"], 1000)

    def test_mp4_probe_and_dense_use_original_container_pts_without_remux(self):
        source = self.sources["mp4"]
        before = dense._stat_identity(source)
        inputs = self.prepare("mp4", fps=8)
        manifest = json.loads(inputs[0].read_text())
        self.assertEqual(manifest["source"]["extension"], ".mp4")
        self.assertEqual(manifest["source"]["absolute_path"], str(source.resolve()))
        row = self.rows(self.extract(inputs))[0]
        self.assertEqual(len(row["assets"]), 48)
        reference = json.loads(self.run_command([
            self.ffprobe, "-v", "error", "-select_streams", "0", "-show_frames",
            "-show_entries", "frame=pts", "-of", "json", str(source)]).stdout)["frames"]
        time_base = Fraction(row["assets"][0]["time_base"])
        self.assertNotEqual(time_base, Fraction(1, 1000))
        for index, asset in enumerate(row["assets"]):
            expected = next(frame["pts"] for frame in reference
                            if frame["pts"] * time_base >= Fraction(1000 + index * 125, 1000))
            self.assertEqual(asset["actual_pts"], expected)
        self.assertEqual(dense._stat_identity(source), before)

    def test_explicit_second_video_stream(self):
        row = self.rows(self.extract(self.prepare("multitrack", video_stream_index=1)))[0]
        self.assertEqual(row["video_stream_index"], 1)
        self.assertTrue(all(a["source_width"] == 640 for a in row["assets"]))

    def test_reference_mismatch_publishes_no_partial_evidence(self):
        inputs = self.prepare()
        with mock.patch.object(dense, "_extract_window", return_value=[]):
            result = self.extract(inputs)
        self.assertEqual(result["status"], dense.STATUS_HOLD_EXTRACTION)
        self.assertFalse((self.run / "output" / "dense-event-windows.jsonl").exists())
        self.assertFalse((self.run / "output" / "evidence-dense").exists())
        self.assertFalse(list((self.run / "output").iterdir()))

    def test_later_event_failure_discards_earlier_event_staging(self):
        inputs = self.prepare()
        req = json.loads(inputs[2].read_text())
        req["events"].append({**req["events"][0], "event_id": "R02-causal"})
        write_json(inputs[2], req)
        original_reference = dense.reference_pts
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise dense.EvidenceError("fixture second-window failure")
            return original_reference(*args, **kwargs)

        with mock.patch.object(dense, "reference_pts", side_effect=fail_second):
            result = self.extract(inputs)
        self.assertEqual(calls, 2)
        self.assertEqual(result["status"], dense.STATUS_HOLD_EXTRACTION)
        self.assertFalse(list((self.run / "output").iterdir()))

    def test_source_stat_change_during_decode_prevents_publication(self):
        inputs = self.prepare()
        # Simulate a changed final stat without mutating even a synthetic source.
        original_identity = dense._stat_identity
        original_extract = dense._extract_window
        extraction_finished = False

        def extract_then_flag(*args, **kwargs):
            nonlocal extraction_finished
            values = original_extract(*args, **kwargs)
            extraction_finished = True
            return values

        def changing_identity(path):
            value = original_identity(path)
            if extraction_finished:
                value["mtime_ns"] += 1
            return value

        with mock.patch.object(dense, "_extract_window", side_effect=extract_then_flag), \
                mock.patch.object(dense, "_stat_identity", side_effect=changing_identity):
            result = self.extract(inputs)
        self.assertEqual(result["status"], dense.STATUS_HOLD_EXTRACTION)
        self.assertFalse(result["source_stat_unchanged"])
        self.assertFalse(list((self.run / "output").iterdir()))

    def test_missing_runtime_and_audio_hold_without_decoding(self):
        inputs = self.prepare()
        with mock.patch.object(dense.capability_gate, "discover_runtime", return_value={"status": "HOLD"}), \
                mock.patch.object(dense, "reference_pts") as reference:
            result = self.extract(inputs)
            self.assertEqual(result["status"], dense.native.STATUS_HOLD_RUNTIME)
            reference.assert_not_called()
        req = json.loads(inputs[2].read_text())
        req["include_audio"] = True
        write_json(inputs[2], req)
        self.assertEqual(self.extract(inputs)["status"], dense.native.STATUS_HOLD_AUDIO)
        self.assertFalse((self.run / "output").exists())

    def test_stale_manifest_and_conflicting_output_fail_closed(self):
        inputs = self.prepare()
        self.rows(self.extract(inputs))
        ledger = self.run / "output" / "dense-event-windows.jsonl"
        original = ledger.read_bytes()
        self.assertEqual(self.extract(inputs)["status"], dense.native.STATUS_HOLD_OUTPUT)
        self.assertEqual(ledger.read_bytes(), original)
        manifest = json.loads(inputs[0].read_text())
        manifest["source"]["size_bytes"] += 1
        write_json(inputs[0], manifest)
        self.assertEqual(self.extract(inputs, "stale")["status"], dense.native.STATUS_HOLD_REQUEST)
        self.assertFalse((self.run / "stale").exists())

    def test_missing_source_bucket_never_passes_sparse_clip(self):
        inputs = self.prepare()
        with mock.patch.object(dense, "reference_pts", return_value=[1000, 6999]):
            result = self.extract(inputs)
        self.assertEqual(result["status"], dense.STATUS_HOLD_EXTRACTION)
        self.assertIn("no frame", result["detail"])
        self.assertFalse((self.run / "output" / "dense-event-windows.jsonl").exists())

    def test_output_escape_and_source_inside_repository_are_rejected(self):
        inputs = self.prepare()
        result = dense.extract_dense_evidence(*inputs, self.run.parent.parent / "outside", project_root=ROOT)
        self.assertEqual(result["status"], dense.native.STATUS_HOLD_REQUEST)
        manifest = json.loads(inputs[0].read_text())
        manifest["source"]["absolute_path"] = str(inputs[0])
        write_json(inputs[0], manifest)
        self.assertEqual(self.extract(inputs)["status"], dense.native.STATUS_HOLD_REQUEST)


if __name__ == "__main__":
    unittest.main()
