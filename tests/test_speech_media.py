import json
from pathlib import Path
import unittest
import uuid
import wave

from valorant_prep.speech import prepare_audio
from valorant_prep.speech.media import fingerprint, inspect_source, run, tool_path

ROOT = Path(__file__).resolve().parents[1]
FFMPEG = tool_path("ffmpeg", ROOT, {})
FFPROBE = tool_path("ffprobe", ROOT, {})


@unittest.skipUnless(FFMPEG and FFPROBE, "Local FFmpeg unavailable")
class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = ROOT / "work" / "vod-runs" / ("test-speech-" + uuid.uuid4().hex)
        cls.work.mkdir(parents=True)
        cls.source = cls.work / "synthetic-offset-gap.mkv"
        # Video global stream 0; mono stream 1; stereo stream 2 begins late and
        # contains a true omitted-PTS gap. Default flag on stream 1 must not win.
        run([FFMPEG, "-nostdin", "-n", "-v", "error", "-f", "lavfi", "-i", "color=s=32x32:r=10:d=5",
             "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=5",
             "-f", "lavfi", "-i", "sine=frequency=700:sample_rate=48000:duration=4",
             "-filter_complex", "[2:a]aselect='not(between(t,1,2))',asetpts=PTS+0.5/TB,pan=stereo|c0=c0|c1=c0[a]",
             "-map", "0:v", "-map", "1:a", "-map", "[a]", "-c:v", "ffv1", "-c:a", "pcm_s16le",
             "-disposition:a:0", "default", "-disposition:a:1", "0", cls.source])
        cls.record = {"source_id": "synthetic", "path": str(cls.source), "fingerprint": fingerprint(cls.source), "synthetic_fixture": True}

    def test_explicit_global_stream_offsets_gaps_channels_and_source_immutable(self):
        before = fingerprint(self.source)
        result = prepare_audio([self.record], [{"source_id": "synthetic", "stream_index": 2}], self.work / "result",
                               {"project_root": str(ROOT), "allow_synthetic_sources": True})
        self.assertEqual(fingerprint(self.source), before)
        self.assertEqual(result["status"], "WITH_GAPS")
        entries = result["audio_manifest"]["sources"]
        self.assertEqual(len(entries), 1, result["gaps"])
        entry = entries[0]
        self.assertEqual(len(entry["all_streams"]), 3)
        self.assertEqual(entry["stream_index"], 2)
        self.assertAlmostEqual(entry["clock"]["origin_source_ms"], 500, delta=1)
        self.assertTrue(any(s["kind"] == "MISSING_SOURCE_ZERO_FILL" for s in entry["clock"]["spans"]))
        with wave.open(entry["original_channels_path"], "rb") as wav:
            self.assertEqual(wav.getnchannels(), 2)
            self.assertEqual(wav.getframerate(), 48000)
        with wave.open(entry["model_audio_path"], "rb") as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getframerate(), 16000)
        self.assertEqual(result["segments"], [])
        self.assertTrue(any(g["stage"] == "asr" for g in result["gaps"]))
        self.assertTrue(any(g["stage"] == "diarization" for g in result["gaps"]))

    def test_no_selection_wrong_stream_and_changed_source_fail_closed(self):
        cfg = {"project_root": str(ROOT), "allow_synthetic_sources": True}
        empty = prepare_audio([self.record], [], self.work / "none", cfg)
        self.assertEqual(empty["audio_manifest"]["sources"], [])
        wrong = prepare_audio([self.record], [{"source_id": "synthetic", "stream_index": 0}], self.work / "wrong", cfg)
        self.assertEqual(wrong["audio_manifest"]["sources"], [])
        altered = dict(self.record, fingerprint={"size_bytes": 1, "mtime_ns": 2})
        changed = prepare_audio([altered], [{"source_id": "synthetic", "stream_index": 2}], self.work / "changed", cfg)
        self.assertIn("SOURCE_FINGERPRINT_CHANGED", str(changed["gaps"]))

    def test_aac_skip_padding_is_post_decoder_clock(self):
        path = self.work / ("synthetic-aac-" + uuid.uuid4().hex + ".m4a")
        run([FFMPEG, "-nostdin", "-n", "-v", "error", "-f", "lavfi", "-i", "sine=sample_rate=44100:duration=2", "-c:a", "aac", path])
        record = {"source_id": "aac", "path": str(path), "fingerprint": fingerprint(path), "synthetic_fixture": True}
        result = prepare_audio([record], [{"source_id": "aac", "stream_index": 0}], self.work / "aac",
                               {"project_root": str(ROOT), "allow_synthetic_sources": True})
        self.assertEqual(len(result["audio_manifest"]["sources"]), 1, result["gaps"])
        clock = result["audio_manifest"]["sources"][0]["clock"]
        self.assertAlmostEqual(clock["origin_source_ms"], 0, delta=1)
        self.assertAlmostEqual(clock["sample_count"] / 44100, 2, delta=.025)
        self.assertEqual(record["fingerprint"], fingerprint(path))

    def test_long_pts_uses_integer_sample_timebase_not_rounded_log(self):
        path = self.work / ("synthetic-longpts-" + uuid.uuid4().hex + ".mkv")
        run([FFMPEG, "-nostdin", "-n", "-v", "error", "-f", "lavfi", "-i", "sine=sample_rate=48000:duration=1",
             "-af", "asetpts=PTS+3600.125/TB", "-c:a", "pcm_s16le", path])
        record = {"source_id": "longpts", "path": str(path), "fingerprint": fingerprint(path), "synthetic_fixture": True}
        result = prepare_audio([record], [{"source_id": "longpts", "stream_index": 0}], self.work / "longpts",
                               {"project_root": str(ROOT), "allow_synthetic_sources": True})
        self.assertEqual(len(result["audio_manifest"]["sources"]), 1, result["gaps"])
        clock = result["audio_manifest"]["sources"][0]["clock"]
        self.assertAlmostEqual(clock["sample_count"] / 48000, 1, delta=1/48000)
        self.assertEqual(len(clock["spans"]), 1)


if __name__ == "__main__":
    unittest.main()
