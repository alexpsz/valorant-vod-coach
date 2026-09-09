import unittest

from valorant_prep.speech import combine_segments
from valorant_prep.speech.clock import build_clock, chunk_windows, owns_word, sample_to_source_ms, source_window


class ClockTests(unittest.TestCase):
    def test_offset_gap_and_resample_coordinates(self):
        clock = build_clock([{"pts_ms": 2250, "samples": 48000}, {"pts_ms": 4250, "samples": 48000}], 48000, 1000)
        self.assertEqual(clock["origin_source_ms"], 1250)
        self.assertEqual(clock["sample_count"], 144000)
        self.assertEqual(sample_to_source_ms(clock, 32000, 16000), 3250)
        self.assertTrue(source_window(clock, .5, 2.5)[1])
        self.assertFalse(source_window(clock, 0, 1)[1])
        self.assertEqual(clock["spans"][1]["kind"], "MISSING_SOURCE_ZERO_FILL")

    def test_backward_pts_rejected_and_quantized_pts_not_trimmed(self):
        with self.assertRaisesRegex(ValueError, "BACKWARD"):
            build_clock([{"pts_ms": 1000, "samples": 48000}, {"pts_ms": 900, "samples": 480}], 48000)
        clock = build_clock([{"pts_ms": 0, "samples": 1024}, {"pts_ms": 21, "samples": 1024}], 48000)
        self.assertEqual(clock["sample_count"], 2048)
        self.assertEqual(len(clock["spans"]), 1)

    def test_context_chunk_boundary_unique_word_owner(self):
        chunks = chunk_windows(125)
        self.assertEqual(chunks[1]["read"], [58, 122])
        for start, end in [(59.7, 60.3), (59, 59.9), (119.9, 120.1), (124, 125)]:
            self.assertEqual(sum(owns_word(c, start, end, i == len(chunks)-1) for i, c in enumerate(chunks)), 1)

    def test_overlap_keeps_two_voices_text_once_unknown_owner(self):
        clock = build_clock([{"pts_ms": 1000, "samples": 160000}], 16000)
        asr = [{"start": 2, "end": 6, "text": "go B", "words": [{"start": 3.1, "end": 3.4, "word": "go B"}]}]
        turns = [{"start": 1, "end": 5, "speaker": "a"}, {"start": 3, "end": 7, "speaker": "b"}]
        source = {"source_id": "pov", "fingerprint": {"size_bytes": 1, "mtime_ns": 2}}
        result = combine_segments(asr, turns, clock, "run", source, 1, "e1", "a1")
        texts = [s for s in result if s["text_raw"]]
        self.assertEqual(len(texts), 1)
        self.assertTrue(texts[0]["overlap"])
        self.assertIsNone(texts[0]["text_owner"])
        self.assertEqual(texts[0]["cluster_ids"], ["run:a", "run:b"])
        self.assertEqual(texts[0]["source_window_ms"][0], 4000)

    def combined(self, asr, turns, duration=20):
        clock = build_clock([{"pts_ms": 0, "samples": int(duration*16000)}], 16000)
        return combine_segments(asr, turns, clock, "run", {"source_id": "s", "fingerprint": {}}, 0, "e", "a")

    def test_subtitle_boundaries_do_not_destroy_clean_single_turn(self):
        asr = [{"start": 1.6, "end": 2.28, "text": "first", "words": [{"start": 1.6, "end": 2.28, "word": "first"}]},
               {"start": 2.8, "end": 3.36, "text": "second", "words": [{"start": 2.8, "end": 3.36, "word": "second"}]}]
        result = self.combined(asr, [{"start": 1.482, "end": 3.659, "speaker": "a"}])
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["quality"]["reference_eligible"])
        self.assertEqual(result[0]["text_raw"], "firstsecond")
        self.assertEqual(result[0]["model_window_s"], [1.482, 3.659])

    def test_long_turn_uses_utterance_or_word_end_and_preserves_text_once(self):
        asr = [{"start": 1, "end": 5, "text": "first", "words": [{"start": 1, "end": 5, "word": "first"}]},
               {"start": 5.5, "end": 12, "text": "second", "words": [{"start": 5.5, "end": 12, "word": "second"}]}]
        result = self.combined(asr, [{"start": 0, "end": 13, "speaker": "a"}])
        self.assertEqual([s["model_window_s"] for s in result], [[0, 5], [5, 13]])
        self.assertEqual("".join(s["text_raw"] for s in result), "firstsecond")
        self.assertTrue(all(s["quality"]["reference_eligible"] for s in result))

    def test_no_word_timing_long_turn_not_arbitrarily_cut_into_clean_references(self):
        asr = [{"start": 0, "end": 13, "text": "unaligned utterance", "words": []}]
        result = self.combined(asr, [{"start": 0, "end": 13, "speaker": "a"}])
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["text_raw"], "unaligned utterance")
        self.assertFalse(result[0]["quality"]["reference_eligible"])
        no_asr = self.combined([], [{"start": 0, "end": 13, "speaker": "a"}])
        self.assertEqual(no_asr[0]["model_window_s"], [0, 13])

    def test_adjacent_speakers_never_merge_to_make_reference(self):
        asr = [{"start": .5, "end": 3.5, "text": "one two", "words": [
            {"start": .5, "end": 1.5, "word": "one"}, {"start": 2.5, "end": 3.5, "word": "two"}]}]
        result = self.combined(asr, [{"start": 0, "end": 2, "speaker": "a"}, {"start": 2, "end": 4, "speaker": "b"}])
        self.assertEqual([s["text_raw"] for s in result], ["one", "two"])
        self.assertEqual([s["cluster_id"] for s in result], ["run:a", "run:b"])

    def test_unaligned_sentence_crossing_speakers_is_once_with_unknown_text_owner(self):
        asr = [{"start": .5, "end": 3.5, "text": "unaligned mixed sentence", "words": []}]
        result = self.combined(asr, [{"start": 0, "end": 2, "speaker": "a"}, {"start": 2, "end": 4, "speaker": "b"}])
        text_rows = [s for s in result if s["text_raw"]]
        self.assertEqual(len(text_rows), 1)
        self.assertIsNone(text_rows[0]["text_owner"])
        self.assertEqual(text_rows[0]["text_source_window_ms"], [500, 3500])
        self.assertEqual(text_rows[0]["text_alignment_status"], "CROSSES_DIARIZATION_BOUNDARY")


if __name__ == "__main__":
    unittest.main()
