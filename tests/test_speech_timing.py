import copy
from pathlib import Path
import tempfile
import unittest
import wave

from valorant_prep.contracts import PrepError
from valorant_prep.speech.media import write_clip
from valorant_prep.speech.timing import clip_seconds_to_source_ms, timing_for_segment, validate_timing_check


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.sources = [{"source_id": "live", "fingerprint": {"size_bytes": 9, "mtime_ns": 10},
                         "streams": [{"index": 0, "codec_type": "video"},
                                     {"index": 2, "codec_type": "audio", "sample_rate": "48000"}]}]
        self.segment = {"segment_id": "s1", "source_id": "live", "stream_index": 2,
                        "source_fingerprint": {"size_bytes": 9, "mtime_ns": 10},
                        "source_window_ms": [2250.01, 4250.03], "model_window_s": [1.00001, 3.00003],
                        "text_source_window_ms": [2400, 4100], "evidence_version": "decode-v1",
                        "clip_path": "not-opened.wav", "clip_sha256": "clip1", "quality": {"missing_source": False}}

    def check(self, status="MATCHED"):
        return validate_timing_check({"segment_id": "s1", "status": status}, self.segment, self.sources)

    def test_sample_rounded_clip_maps_to_delayed_source_not_model_clock(self):
        timing = timing_for_segment(self.segment, self.sources)
        self.assertEqual(timing["status"], "UNVERIFIED")
        self.assertAlmostEqual(timing["clip_source_window_ms"][0], 2250)
        self.assertAlmostEqual(timing["clip_duration_s"], 96001 / 48000)
        self.assertAlmostEqual(clip_seconds_to_source_ms(timing, 1), 3250)
        self.assertAlmostEqual(clip_seconds_to_source_ms(timing, timing["clip_duration_s"]), 4250 + 1000 / 48000)

    def test_mapping_duration_matches_actual_clip_writer_at_fractional_samples(self):
        work = Path(__file__).resolve().parents[1] / "work" / "vod-runs"
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="test-speech-timing-", dir=work) as folder:
            original, clip = Path(folder) / "synthetic.wav", Path(folder) / "clip.wav"
            with wave.open(str(original), "wb") as wav:
                wav.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                wav.writeframes(bytes(4 * 48000 * 4))
            before = (original.stat().st_size, original.stat().st_mtime_ns)
            write_clip(original, clip, *self.segment["model_window_s"])
            with wave.open(str(clip), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 2)
                self.assertEqual(wav.getnframes(), 96001)
                self.assertEqual(timing_for_segment(self.segment, self.sources)["clip_duration_s"],
                                 wav.getnframes() / wav.getframerate())
            self.assertEqual((original.stat().st_size, original.stat().st_mtime_ns), before)

    def test_human_check_applies_only_to_exact_segment_and_does_not_edit_input(self):
        before = copy.deepcopy((self.segment, self.sources))
        check = self.check()
        timing = timing_for_segment(self.segment, self.sources, [check])
        self.assertEqual(timing["status"], "USER_CHECKED")
        self.assertEqual(timing["verification_scope"], "THIS_SEGMENT")
        self.assertFalse(timing["whole_source_sync_verified"])
        self.assertTrue(timing["requires_other_source_windows"])
        other = dict(self.segment, segment_id="s2")
        self.assertEqual(timing_for_segment(other, self.sources, [check])["status"], "UNVERIFIED")
        self.assertEqual((self.segment, self.sources), before)
        timing["current_check"]["anchor_reference"]["source_window_ms"][0] = -99
        self.assertEqual(check["anchor_reference"]["source_window_ms"][0], 2250.01)

    def test_latest_human_mismatch_replaces_matched_without_changing_clock(self):
        checks = [self.check(), self.check("MISMATCH")]
        timing = timing_for_segment(self.segment, self.sources, checks)
        self.assertEqual(timing["status"], "ISSUE")
        self.assertEqual(timing["current_check"]["status"], "MISMATCH")
        self.assertAlmostEqual(clip_seconds_to_source_ms(timing, 0), 2250)

    def test_changed_source_or_extraction_or_clip_invalidates_check(self):
        check = self.check()
        for key, value in [("evidence_version", "decode-v2"), ("clip_sha256", "clip2"),
                           ("text_source_window_ms", [2401, 4100]),
                           ("model_window_s", [2.00001, 4.00003])]:
            with self.subTest(key=key):
                changed = dict(self.segment, **{key: value})
                self.assertEqual(timing_for_segment(changed, self.sources, [check])["status"], "STALE")
        changed_sources = copy.deepcopy(self.sources)
        changed_sources[0]["fingerprint"]["mtime_ns"] += 1
        self.assertEqual(timing_for_segment(self.segment, changed_sources, [check])["status"], "STALE")
        with self.assertRaises(PrepError):
            validate_timing_check({"segment_id": "s1", "status": "MATCHED"}, self.segment, changed_sources)

    def test_latest_stale_check_does_not_resurrect_previous_match(self):
        checks = [self.check(), self.check()]
        checks[-1]["clip_sha256"] = "old-bytes"
        self.assertEqual(timing_for_segment(self.segment, self.sources, checks)["status"], "STALE")

    def test_explicit_stream_and_clip_are_required(self):
        for changes in [{"stream_index": 0}, {"stream_index": True}, {"clip_sha256": None}, {"clip_path": None}]:
            with self.subTest(changes=changes):
                self.assertEqual(timing_for_segment(dict(self.segment, **changes), self.sources)["status"], "UNAVAILABLE")
        self.assertEqual(timing_for_segment(self.segment, [])["status"], "UNAVAILABLE")

    def test_invalid_numeric_windows_and_mapping_positions_fail_closed(self):
        for window in [[0, float("nan")], [True, 2], [3, 2], [1], [0, float("inf")]]:
            self.assertEqual(timing_for_segment(dict(self.segment, model_window_s=window), self.sources)["status"], "UNAVAILABLE")
        timing = timing_for_segment(self.segment, self.sources)
        for seconds in [-.1, 100, float("nan"), float("inf"), True, "1"]:
            with self.subTest(seconds=seconds), self.assertRaises(PrepError):
                clip_seconds_to_source_ms(timing, seconds)

    def test_source_gaps_and_clock_mismatch_cannot_be_human_promoted(self):
        for changes in [{"quality": {"missing_source": True}}, {"source_window_ms": [2250, 4300]}]:
            with self.subTest(changes=changes):
                segment = dict(self.segment, **changes)
                self.assertEqual(timing_for_segment(segment, self.sources)["status"], "ISSUE")
                with self.assertRaises(PrepError):
                    validate_timing_check({"segment_id": "s1", "status": "MATCHED"}, segment, self.sources)

    def test_cross_boundary_text_is_displayed_without_clamping(self):
        segment = dict(self.segment, text_source_window_ms=[2000, 4500])
        timing = timing_for_segment(segment, self.sources)
        self.assertTrue(timing["text_extends_beyond_clip"])
        self.assertEqual(timing["text_source_window_ms"], [2000, 4500])

    def test_text_boundary_warning_ignores_quantization_but_keeps_real_overrun(self):
        segment = dict(self.segment, source_window_ms=[79360.333, 82735.333],
                       model_window_s=[1, 4.375])
        tolerance = 1 + 1000 / 48000
        start, end = segment["source_window_ms"]
        for text, warning in [([79360, 80000], False),
                              ([start - tolerance, end + tolerance], False),
                              ([start - tolerance - .1, end], True),
                              ([start, end + tolerance + .1], True)]:
            with self.subTest(text=text):
                timing = timing_for_segment(dict(segment, text_source_window_ms=text), self.sources)
                self.assertEqual(timing["text_extends_beyond_clip"], warning)
                self.assertEqual(timing["text_source_window_ms"], text)
                self.assertEqual(timing["source_window_ms"], [start, end])

    def test_post_rejects_global_scope_offsets_and_spoofed_anchor(self):
        for changes in [{"scope": "WHOLE_MATCH"}, {"offset_ms": 100}, {"anchor_reference": {}},
                        {"status": "USER_CHECKED"}, {"segment_id": "s2"}, {"note": "x" * 2001}, {"note": 1}]:
            with self.subTest(changes=changes), self.assertRaises(PrepError):
                validate_timing_check({"segment_id": "s1", "status": "MATCHED", **changes}, self.segment, self.sources)


if __name__ == "__main__":
    unittest.main()
