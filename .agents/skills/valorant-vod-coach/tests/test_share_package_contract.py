from __future__ import annotations

import hashlib
import importlib.util
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = SKILL_ROOT / "scripts" / "validate_share_package.py"
SPEC = importlib.util.spec_from_file_location("valorant_validate_share_package", MODULE_PATH)
assert SPEC and SPEC.loader
validator = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = validator
SPEC.loader.exec_module(validator)


def _write_docx(path: Path, text: str) -> None:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document_xml)


def _write_manifest(root: Path) -> None:
    manifest = root / "SHA256SUMS.txt"
    lines: list[str] = []
    for path in sorted((item for item in root.rglob("*") if item.is_file() and item != manifest), key=lambda item: item.as_posix().casefold()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.relative_to(root).as_posix()}")
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _make_valid_package(root: Path) -> None:
    (root / "images").mkdir(parents=True)
    (root / "images" / "panel.png").write_bytes(b"\x89PNG\r\n\x1a\nfixture")
    for role in ("personal", "team"):
        (root / f"coach_{role}.md").write_text(
            f"# {role} report\n\n![panel](images/panel.png)\n",
            encoding="utf-8",
        )
        (root / f"coach_{role}.txt").write_text(f"{role} report\n", encoding="utf-8")
        _write_docx(root / f"coach_{role}.docx", f"{role} report")
        (root / f"coach_{role}.pdf").write_bytes(b"%PDF-1.4\n% fixture\n%%EOF\n")

    (root / "interactive_review.html").write_text(
        """<!doctype html><html><body>
<input id="liveFile" type="file"><video id="liveVideo"></video>
<input id="replayFile" type="file"><video id="replayVideo"></video>
<button class="jump" data-live="10.25" data-replay="8.5">Jump</button>
<img src="images/panel.png" alt="panel">
<script>const localVideo = URL.createObjectURL(file);</script>
</body></html>
""",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# Coaching share package\n", encoding="utf-8")
    _write_manifest(root)


def _error_codes(result) -> set[str]:
    return {error.split(":", 1)[0] for error in result.errors}


class SharePackageContractTests(unittest.TestCase):
    def test_valid_directory_and_wrapped_zip(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            temp = Path(temporary_directory)
            package = temp / "package"
            package.mkdir()
            _make_valid_package(package)

            directory_result = validator.validate_share_package(package)
            self.assertTrue(directory_result.ok, directory_result.errors)
            self.assertEqual(directory_result.metrics["checksum_target_count"], directory_result.metrics["checksum_match_count"])
            self.assertEqual(directory_result.metrics["html_jump_button_count"], 1)

            archive_path = temp / "package.zip"
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted((item for item in package.rglob("*") if item.is_file()), key=lambda item: item.as_posix().casefold()):
                    archive.write(path, f"coaching-share/{path.relative_to(package).as_posix()}")
            zip_result = validator.validate_share_package(archive_path)
            self.assertTrue(zip_result.ok, zip_result.errors)
            self.assertEqual(zip_result.metrics["package_kind"], "zip")

    def test_invalid_package_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            package = Path(temporary_directory) / "package"
            package.mkdir()
            _make_valid_package(package)

            (package / "coach_team.pdf").unlink()
            (package / "coach_personal.md").write_text(
                "FIGURE 02\nC:\\Users\\example-user\\private.png\n![missing](images/missing.png)\n",
                encoding="utf-8",
            )
            (package / "interactive_review.html").write_text(
                '<input id="live" type="file"><video id="live"></video>'
                '<button class="jump" data-live="1">Jump</button>',
                encoding="utf-8",
            )
            (package / "qa").mkdir()
            (package / "qa" / "page.png").write_bytes(b"fixture")
            (package / "source.mkv").write_bytes(b"must never be decoded")

            result = validator.validate_share_package(package)
            self.assertFalse(result.ok)
            codes = _error_codes(result)
            self.assertTrue(
                {
                    "FORBIDDEN_DIRECTORY",
                    "FORBIDDEN_VIDEO",
                    "REQUIRED_ROLE_FILE",
                    "FORBIDDEN_TEXT",
                    "IMAGE_REFERENCE_MISSING",
                    "HTML_FILE_PICKER",
                    "HTML_PLAYER",
                    "HTML_JUMP_TIMES",
                    "CHECKSUM_EXTRA",
                    "CHECKSUM_MISMATCH",
                }.issubset(codes),
                result.errors,
            )

    def test_structural_pass_does_not_claim_content_acceptance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            package = Path(temporary_directory) / "package"
            package.mkdir()
            _make_valid_package(package)
            # The structural validator cannot settle contradictory coaching prose.
            # Expose that boundary even when file/link/checksum checks all pass.
            with (package / "coach_personal.md").open("a", encoding="utf-8") as report:
                report.write("\nR24 final kill attribution is unresolved.\n")
            with (package / "coach_team.md").open("a", encoding="utf-8") as report:
                report.write("\nR24 final kill belongs to teammate A.\n")
            _write_manifest(package)

            payload = validator.validate_share_package(package).as_dict()
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["status"], "PASS")
            self.assertEqual(payload["scope"], "PACKAGE_STRUCTURE_ONLY")
            self.assertIn("CROSS_REPORT_FACTUAL_CONSISTENCY", payload["unverified_gates"])
            self.assertIn("TACTICAL_CONTENT", payload["unverified_gates"])
            self.assertIn("HTML_RUNTIME_AND_OFFLINE_BEHAVIOR", payload["unverified_gates"])


if __name__ == "__main__":
    unittest.main()
