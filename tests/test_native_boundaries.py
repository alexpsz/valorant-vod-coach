"""Real synthetic 60 FPS checks for half-open native windows and bounded reads."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / '.agents/skills/valorant-vod-coach/scripts'
sys.path.insert(0, str(SCRIPTS)) if str(SCRIPTS) not in sys.path else None
import extract_evidence as native

FFMPEG = os.environ.get('VALORANT_TEST_FFMPEG') or shutil.which('ffmpeg')
FFPROBE = os.environ.get('VALORANT_TEST_FFPROBE') or shutil.which('ffprobe')


class NativeCommandBoundTests(unittest.TestCase):
    def test_input_read_has_finite_duration_and_origin_relative_seek(self):
        with patch.object(native.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, stderr=b'')) as execute:
            native._run_native_window(Path('ffmpeg'), Path('synthetic.mkv'), Path('derived'),
                                      start_pts_ms=17000, end_pts_ms=17500, source_start_ms=10000, timeout_seconds=30)
        command = execute.call_args.args[0]
        self.assertLess(command.index('-t'), command.index('-i'))
        self.assertEqual(command[command.index('-t') + 1], '5.5')
        self.assertEqual(command[command.index('-ss') + 1], '2')
        self.assertIn('trim=start=17:end=17.5', command[command.index('-vf') + 1])
        self.assertFalse(execute.call_args.kwargs['shell'])


@unittest.skipUnless(FFMPEG and FFPROBE, 'Explicit FFmpeg/ffprobe required for synthetic native extraction')
class NativeFrameBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = ROOT / 'work/vod-runs'
        work.mkdir(parents=True, exist_ok=True)
        cls.temp = tempfile.TemporaryDirectory(prefix='native-boundaries-', dir=work)
        cls.base = Path(cls.temp.name)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.sources = {}
        for offset, codec in ((0, 'ffv1'), (10, 'ffv1'), (0, 'mpeg4')):
            source = cls.base / f'synthetic-offset-{offset}-{codec}.mkv'
            encoding = ['-c:v', codec] + (['-bf', '2', '-g', '60', '-q:v', '2'] if codec == 'mpeg4' else [])
            subprocess.run([FFMPEG, '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x90:rate=60:duration=9', *encoding,
                            '-output_ts_offset', str(offset), '-n', str(source)],
                           check=True, capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            cls.sources[offset, codec] = source

    def verify_window(self, offset, start, end, codec='ffv1'):
        source = self.sources[offset, codec]
        stat = source.stat()
        target = self.base / f'frames-{offset}-{codec}'
        target.mkdir()
        actual = native._run_native_window(Path(FFMPEG), source, target,
                  start_pts_ms=start, end_pts_ms=end, source_start_ms=offset * 1000, timeout_seconds=30)
        reference = native._run_reference_pts(Path(FFPROBE), source,
                  start_pts_ms=start, end_pts_ms=end, timeout_seconds=30)
        self.assertEqual(len(actual), 30, actual)
        self.assertEqual(actual, reference)
        self.assertTrue(all(start <= pts < end for pts in actual))
        self.assertNotIn(end, actual)
        result = native.assess_native_coverage(actual, reference, start_pts_ms=start,
                          end_pts_ms=end, nominal_fps=native.Decimal(60))
        self.assertEqual(result['status'], native.COVERAGE_PASS, result)
        self.assertEqual(len(list(target.glob('*.png'))), 30)
        self.assertTrue(all(native._png_dimensions(p) == (160, 90) for p in target.glob('*.png')))
        self.assertEqual((source.stat().st_size, source.stat().st_mtime_ns), (stat.st_size, stat.st_mtime_ns))

    def test_exact_half_second_boundary(self):
        self.verify_window(0, 1000, 1500)

    def test_nonzero_origin_late_absolute_window(self):
        self.verify_window(10, 17000, 17500)

    def test_reordered_b_frames(self):
        self.verify_window(0, 1000, 1500, 'mpeg4')
