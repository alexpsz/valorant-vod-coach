"""Local browser checks use only small synthetic files in ignored run storage."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from valorant_prep.contracts import PrepError
from valorant_prep.media import browse_files


class FileBrowserTests(unittest.TestCase):
    def setUp(self):
        runs = Path(__file__).resolve().parents[1] / "work/vod-runs"
        runs.mkdir(parents=True, exist_ok=True)
        # Retain tiny fixtures under ignored work; no recursive deletion needed.
        self.directory = Path(tempfile.mkdtemp(prefix="picker-fix-", dir=runs))

    def assert_error(self, code, path):
        with self.assertRaises(PrepError) as caught:
            browse_files(path)
        self.assertEqual(caught.exception.code, code)

    def test_filters_sort_unicode_and_source_immutability(self):
        for name in ("z folder", "A folder", ".private"):
            (self.directory / name).mkdir()
        for name in ("录像 空格.MP4", "a.mkv", "b.mov", "c.avi", "d.webm", "e.m4v", "notes.txt", ".hidden.mp4"):
            (self.directory / name).write_bytes(b"synthetic fixture")
        source = self.directory / "录像 空格.MP4"
        before = source.stat()
        with patch("valorant_prep.media.subprocess.run", side_effect=AssertionError("No probing")), patch("pathlib.Path.open", side_effect=AssertionError("No content reads")):
            result = browse_files(str(self.directory))
        self.assertEqual([item["name"] for item in result["entries"]], ["A folder", "z folder", "a.mkv", "b.mov", "c.avi", "d.webm", "e.m4v", "录像 空格.MP4"])
        self.assertEqual(result["entries"][-1]["size_bytes"], before.st_size)
        self.assertEqual((source.stat().st_size, source.stat().st_mtime_ns), (before.st_size, before.st_mtime_ns))
        self.assertEqual(result["parent"], str(self.directory.parent))
        self.assertFalse(result["truncated"])

    def test_invalid_missing_and_non_directory_paths(self):
        self.assert_error("ABSOLUTE_PATH_REQUIRED", "relative/path")
        self.assert_error("INVALID_DIRECTORY", 123)
        self.assert_error("INVALID_DIRECTORY", "\x00")
        self.assert_error("DIRECTORY_NOT_FOUND", str(self.directory / "missing"))
        file = self.directory / "file.mp4"
        file.touch()
        self.assert_error("NOT_A_DIRECTORY", str(file))

    def test_unc_rejected_before_filesystem_access(self):
        with patch("pathlib.Path.lstat", side_effect=AssertionError("Network touched")):
            self.assert_error("LOCAL_DIRECTORY_REQUIRED", "\\\\server\\share")
            self.assert_error("LOCAL_DIRECTORY_REQUIRED", "//server/share")

    def test_permission_denied(self):
        with patch("valorant_prep.media.os.scandir", side_effect=PermissionError("denied")):
            self.assert_error("DIRECTORY_ACCESS_DENIED", str(self.directory))

    def test_default_videos_or_home(self):
        with patch("valorant_prep.media.Path.home", return_value=self.directory):
            self.assertEqual(browse_files()["path"], str(self.directory))
            (self.directory / "Videos").mkdir()
            self.assertEqual(browse_files("")["path"], str(self.directory / "Videos"))

    def test_bounded_results(self):
        for index in range(1001):
            (self.directory / f"{index:04}.mp4").touch()
        result = browse_files(str(self.directory))
        self.assertEqual(len(result["entries"]), 1000)
        self.assertTrue(result["truncated"])

    @unittest.skipUnless(os.name == "nt", "Windows drive policy")
    def test_mapped_drive_rejected(self):
        with patch("ctypes.windll.kernel32.GetDriveTypeW", return_value=4):
            self.assert_error("LOCAL_DIRECTORY_REQUIRED", str(self.directory))

    def test_reparse_directory_rejected(self):
        metadata = self.directory.stat()
        class ReparseStat:
            st_mode = metadata.st_mode
            st_file_attributes = 0x400
        with patch("pathlib.Path.lstat", return_value=ReparseStat()):
            self.assert_error("DIRECTORY_LINK_UNSUPPORTED", str(self.directory))


if __name__ == "__main__":
    unittest.main()
