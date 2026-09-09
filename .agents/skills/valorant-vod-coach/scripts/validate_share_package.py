#!/usr/bin/env python3
"""Validate a paired-review share package without decoding source media.

The validator accepts either an unpacked directory or its final ZIP.  It uses
only the Python standard library, reads ZIPs in place, and deliberately avoids
PDF rendering or video inspection.  SHA256SUMS covers package members other
than the checksum file itself and optional ZIP containers.  PASS describes only
package structure; content, rendered pages, and browser behavior need separate QA.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import re
import sys
import zipfile
import zlib
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Iterable, Sequence
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree


REQUIRED_EXTENSIONS = (".md", ".txt", ".docx", ".pdf")
VIDEO_EXTENSIONS = {
    ".3gp",
    ".avi",
    ".flv",
    ".m2ts",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".mts",
    ".ogv",
    ".ts",
    ".webm",
    ".wmv",
}
TEXT_EXTENSIONS = {
    ".css",
    ".csv",
    ".htm",
    ".html",
    ".js",
    ".json",
    ".md",
    ".svg",
    ".tsv",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
FORBIDDEN_DIRECTORY_NAMES = {"qa", "scripts"}
PERSONAL_TOKENS = ("个人", "玩家", "personal", "individual", "player", "pov", "first-person", "first_person", "firstperson")
TEAM_TOKENS = ("全队", "团队", "队伍", "team", "squad")
LIVE_TOKENS = ("live", "first-person", "first_person", "firstperson", "pov", "第一视角", "实时")
REPLAY_TOKENS = ("replay", "global", "overview", "回放", "全局")
IMAGE_EXTENSIONS = {".avif", ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"}
CHECKSUM_NAME_RE = re.compile(r"^sha256sums(?:\.txt)?$", re.IGNORECASE)
README_NAME_RE = re.compile(r"^readme(?:[._-].*)?$", re.IGNORECASE)
CHECKSUM_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})[ \t]+\*?(.+?)\s*$")
VALIDATION_SCOPE = "PACKAGE_STRUCTURE_ONLY"
UNVERIFIED_GATES = (
    "TACTICAL_CONTENT",
    "CROSS_REPORT_FACTUAL_CONSISTENCY",
    "SEMANTIC_COVERAGE",
    "RENDERED_PAGE_QUALITY",
    "HTML_RUNTIME_AND_OFFLINE_BEHAVIOR",
    "COMPLETE_PRIVACY_REVIEW",
)

FORBIDDEN_TEXT_PATTERNS = (
    ("ABSOLUTE_USER_PATH", "absolute C:\\Users path", re.compile(r"(?i)(?<![A-Za-z0-9])c:[\\/]+users[\\/]")),
    ("FILE_URI", "file:/// URI", re.compile(r"(?i)file:///")),
    ("WORK_VOD_PATH", "work/vod-runs path", re.compile(r"(?i)work[\\/]+vod-runs")),
    ("INTERNAL_FIGURE", "internal FIGURE marker", re.compile(r"(?<![A-Za-z0-9])FIGURE(?=$|[^A-Za-z0-9])")),
    ("INTERNAL_FIGNN", "internal figNN marker", re.compile(r"(?i)(?<![A-Za-z0-9])fig[_ -]?\d{1,3}(?![A-Za-z0-9])")),
)


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, object] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add_error(self, code: str, message: str) -> None:
        self.errors.append(f"{code}: {message}")

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "status": "PASS" if self.ok else "REVISE",
            "scope": VALIDATION_SCOPE,
            "unverified_gates": list(UNVERIFIED_GATES),
            "errors": self.errors,
            "warnings": self.warnings,
            "metrics": self.metrics,
        }


def _normalise_member_name(raw_name: str) -> str | None:
    candidate = raw_name.replace("\\", "/")
    if candidate.startswith("/") or re.match(r"^[A-Za-z]:", candidate):
        return None
    name = candidate.strip("/")
    if not name:
        return None
    parts = PurePosixPath(name).parts
    if any(part in {"", ".", ".."} for part in parts):
        return None
    return PurePosixPath(*parts).as_posix()


class PackageReader(AbstractContextManager["PackageReader"]):
    """Small common view over a directory or a ZIP archive."""

    kind: str
    source: Path
    files: set[str]
    dirs: set[str]
    setup_errors: list[tuple[str, str]]

    def open_binary(self, relative_path: str) -> BinaryIO:
        raise NotImplementedError

    def read_bytes(self, relative_path: str) -> bytes:
        with self.open_binary(relative_path) as handle:
            return handle.read()

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class DirectoryReader(PackageReader):
    def __init__(self, source: Path) -> None:
        self.kind = "directory"
        self.source = source.resolve()
        self.files = set()
        self.dirs = set()
        self.setup_errors = []
        for path in sorted(source.rglob("*"), key=lambda item: item.as_posix().casefold()):
            relative = path.relative_to(source).as_posix()
            if path.is_symlink():
                self.setup_errors.append(("PACKAGE_SYMLINK", f"symlink is not allowed: {relative}"))
                continue
            if path.is_dir():
                self.dirs.add(relative)
            elif path.is_file():
                self.files.add(relative)

    def open_binary(self, relative_path: str) -> BinaryIO:
        return (self.source / PurePosixPath(relative_path)).open("rb")


class ZipReader(PackageReader):
    def __init__(self, source: Path) -> None:
        self.kind = "zip"
        self.source = source.resolve()
        self.files = set()
        self.dirs = set()
        self.setup_errors = []
        self._archive = zipfile.ZipFile(source, "r")

        safe_entries: list[tuple[zipfile.ZipInfo, str]] = []
        for info in self._archive.infolist():
            normalised = _normalise_member_name(info.filename)
            if normalised is None:
                self.setup_errors.append(("ZIP_MEMBER_PATH", f"unsafe ZIP member: {info.filename!r}"))
                continue
            safe_entries.append((info, normalised))

        file_names = [name for info, name in safe_entries if not info.is_dir()]
        prefix = ""
        if file_names:
            first_parts = {PurePosixPath(name).parts[0] for name in file_names}
            if len(first_parts) == 1 and all(len(PurePosixPath(name).parts) > 1 for name in file_names):
                prefix = next(iter(first_parts)) + "/"

        self._members: dict[str, zipfile.ZipInfo] = {}
        for info, name in safe_entries:
            if prefix and name == prefix.rstrip("/"):
                continue
            if prefix and name.startswith(prefix):
                name = name[len(prefix) :]
            if not name:
                continue
            parts = PurePosixPath(name).parts
            for index in range(1, len(parts)):
                self.dirs.add(PurePosixPath(*parts[:index]).as_posix())
            if info.is_dir():
                self.dirs.add(name.rstrip("/"))
                continue
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                self.setup_errors.append(("PACKAGE_SYMLINK", f"ZIP symlink is not allowed: {name}"))
                continue
            if name in self._members:
                self.setup_errors.append(("ZIP_DUPLICATE_MEMBER", f"duplicate ZIP member: {name}"))
                continue
            self._members[name] = info
            self.files.add(name)

    def open_binary(self, relative_path: str) -> BinaryIO:
        return self._archive.open(self._members[relative_path], "r")

    def __exit__(self, exc_type, exc, traceback) -> None:
        self._archive.close()
        return None


def _open_package(path: Path) -> PackageReader:
    if path.is_dir():
        return DirectoryReader(path)
    if path.is_file() and path.suffix.casefold() == ".zip":
        return ZipReader(path)
    raise ValueError("package must be an existing directory or .zip file")


def _contains_token(text: str, token: str) -> bool:
    lowered = text.casefold()
    token_lower = token.casefold()
    if any(ord(character) > 127 for character in token_lower):
        return token_lower in lowered
    return re.search(rf"(?<![a-z0-9]){re.escape(token_lower)}(?![a-z0-9])", lowered) is not None


def _role_matches(file_name: str) -> set[str]:
    stem = PurePosixPath(file_name).stem
    roles: set[str] = set()
    if any(_contains_token(stem, token) for token in PERSONAL_TOKENS):
        roles.add("personal")
    if any(_contains_token(stem, token) for token in TEAM_TOKENS):
        roles.add("team")
    return roles


def _scan_forbidden_text(label: str, text: str, result: ValidationResult) -> None:
    for code, description, pattern in FORBIDDEN_TEXT_PATTERNS:
        if pattern.search(text):
            result.add_error("FORBIDDEN_TEXT", f"{label} contains {description} ({code})")


def _decode_text(data: bytes, label: str, result: ValidationResult) -> str | None:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        result.add_error("TEXT_DECODE", f"{label} is not valid UTF-8: {error}")
        return None


def _docx_search_text(data: bytes, label: str, result: ValidationResult) -> str | None:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        result.add_error("DOCX_READ", f"{label} is not a readable DOCX ZIP")
        return None
    fragments: list[str] = []
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
            for name in sorted(archive.namelist()):
                lowered = name.casefold()
                if not (lowered.endswith(".xml") or lowered.endswith(".rels")):
                    continue
                raw = archive.read(name)
                fragments.append(raw.decode("utf-8", errors="replace"))
                try:
                    root = ElementTree.fromstring(raw)
                except ElementTree.ParseError:
                    continue
                fragments.append("".join(root.itertext()))
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        result.add_error("DOCX_READ", f"cannot inspect {label}: {error}")
        return None
    return "\n".join(fragments)


def _pdf_search_text(data: bytes) -> str:
    """Return searchable raw/inflated PDF strings without rendering pages."""

    blobs = [data]
    for match in re.finditer(rb"stream\s*\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        stream = match.group(1)
        for window_bits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                blobs.append(zlib.decompress(stream, window_bits))
                break
            except zlib.error:
                continue
    fragments: list[str] = []
    for blob in blobs:
        fragments.append(blob.decode("latin-1", errors="ignore"))
        fragments.append(blob.decode("utf-8", errors="ignore"))
        fragments.append(blob.decode("utf-16-le", errors="ignore"))
        fragments.append(blob.decode("utf-16-be", errors="ignore"))
    return "\n".join(fragments)


class _ShareHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.file_inputs: list[dict[str, str]] = []
        self.videos: list[dict[str, str]] = []
        self.jump_buttons: list[dict[str, str]] = []
        self.image_sources: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name.casefold(): value or "" for name, value in attrs}
        tag = tag.casefold()
        if tag == "input" and values.get("type", "").casefold() == "file":
            self.file_inputs.append(values)
        elif tag == "video":
            self.videos.append(values)
        elif tag == "button":
            classes = values.get("class", "").casefold().split()
            if "jump" in classes or "data-live" in values or "data-replay" in values:
                self.jump_buttons.append(values)
        elif tag == "img" and values.get("src"):
            self.image_sources.append(values["src"])


def _control_roles(attrs: dict[str, str]) -> set[str]:
    identity = " ".join(
        attrs.get(key, "")
        for key in ("id", "name", "class", "data-role", "data-source", "aria-label", "title")
    )
    identity = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", identity)
    roles: set[str] = set()
    if any(_contains_token(identity, token) for token in LIVE_TOKENS):
        roles.add("live")
    if any(_contains_token(identity, token) for token in REPLAY_TOKENS):
        roles.add("replay")
    return roles


def _validate_html(html_path: str, text: str, result: ValidationResult) -> list[tuple[str, str]]:
    parser = _ShareHTMLParser()
    try:
        parser.feed(text)
        parser.close()
    except Exception as error:  # HTMLParser may expose malformed entity errors.
        result.add_error("HTML_PARSE", f"cannot parse {html_path}: {error}")
        return []

    input_roles = [_control_roles(attrs) for attrs in parser.file_inputs]
    video_roles = [_control_roles(attrs) for attrs in parser.videos]
    for role in ("live", "replay"):
        if not any(role in roles for roles in input_roles):
            result.add_error("HTML_FILE_PICKER", f"{html_path} lacks a recognisable {role} file picker")
        if not any(role in roles for roles in video_roles):
            result.add_error("HTML_PLAYER", f"{html_path} lacks a recognisable {role} video player")

    if not parser.jump_buttons:
        result.add_error("HTML_JUMP_BUTTON", f"{html_path} has no independent live/replay jump button")
    invalid_jump_indexes: list[int] = []
    for index, attrs in enumerate(parser.jump_buttons, start=1):
        values: list[float] = []
        for key in ("data-live", "data-replay"):
            try:
                value = float(attrs[key])
            except (KeyError, TypeError, ValueError):
                invalid_jump_indexes.append(index)
                break
            if not math.isfinite(value) or value < 0:
                invalid_jump_indexes.append(index)
                break
            values.append(value)
    if invalid_jump_indexes:
        joined = ", ".join(str(index) for index in sorted(set(invalid_jump_indexes)))
        result.add_error("HTML_JUMP_TIMES", f"{html_path} jump button(s) {joined} lack two valid non-negative times")

    result.metrics["html_file_picker_count"] = len(parser.file_inputs)
    result.metrics["html_player_count"] = len(parser.videos)
    result.metrics["html_jump_button_count"] = len(parser.jump_buttons)
    return [(html_path, source) for source in parser.image_sources]


INLINE_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(\s*(<[^>]+>|[^\s)]+)", re.MULTILINE)
REFERENCE_MARKDOWN_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\[([^\]]*)\]", re.MULTILINE)
REFERENCE_DEFINITION_RE = re.compile(r"^\s*\[([^\]]+)\]:\s*(<[^>]+>|\S+)", re.MULTILINE)
CSS_IMAGE_RE = re.compile(r"(?<![A-Za-z0-9_])url\(\s*(['\"]?)([^)'\"]+)\1\s*\)", re.IGNORECASE)


def _markdown_image_references(markdown_path: str, text: str) -> list[tuple[str, str]]:
    references: list[tuple[str, str]] = []
    for match in INLINE_MARKDOWN_IMAGE_RE.finditer(text):
        references.append((markdown_path, match.group(1).strip("<>")))
    definitions = {
        match.group(1).strip().casefold(): match.group(2).strip("<>")
        for match in REFERENCE_DEFINITION_RE.finditer(text)
    }
    for match in REFERENCE_MARKDOWN_IMAGE_RE.finditer(text):
        key = (match.group(2) or match.group(1)).strip().casefold()
        if key in definitions:
            references.append((markdown_path, definitions[key]))
    parser = _ShareHTMLParser()
    parser.feed(text)
    references.extend((markdown_path, source) for source in parser.image_sources)
    return references


def _normalise_reference(source_path: str, raw_reference: str) -> tuple[str | None, str | None]:
    reference = raw_reference.strip().strip("<>")
    parsed = urlsplit(reference)
    if parsed.scheme.casefold() == "data":
        return None, None
    if parsed.scheme or parsed.netloc or reference.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", reference):
        return None, "non-local"
    decoded = unquote(parsed.path).replace("\\", "/")
    if not decoded:
        return None, "empty"
    stack = list(PurePosixPath(source_path).parent.parts)
    for part in PurePosixPath(decoded).parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not stack:
                return None, "escapes package"
            stack.pop()
        else:
            stack.append(part)
    if not stack:
        return None, "empty"
    return PurePosixPath(*stack).as_posix(), None


def _validate_image_references(
    reader: PackageReader,
    references: Iterable[tuple[str, str]],
    result: ValidationResult,
) -> None:
    unique_references = sorted(set(references), key=lambda item: (item[0].casefold(), item[1].casefold()))
    for source_path, raw_reference in unique_references:
        normalised, problem = _normalise_reference(source_path, raw_reference)
        if problem:
            result.add_error("IMAGE_REFERENCE", f"{source_path} has {problem} image reference: {raw_reference}")
            continue
        if normalised is None:  # data: URI; no file reference to verify.
            continue
        if normalised not in reader.files:
            result.add_error("IMAGE_REFERENCE_MISSING", f"{source_path} references missing image: {normalised}")
            continue
        if PurePosixPath(normalised).suffix.casefold() not in IMAGE_EXTENSIONS:
            result.add_error("IMAGE_REFERENCE_TYPE", f"{source_path} image reference is not a supported image: {normalised}")
    result.metrics["image_reference_count"] = len(unique_references)


def _parse_checksum_manifest(text: str, manifest_path: str, result: ValidationResult) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = CHECKSUM_LINE_RE.match(raw_line)
        if not match:
            result.add_error("CHECKSUM_PARSE", f"{manifest_path}:{line_number} is not a SHA-256 manifest line")
            continue
        digest, raw_path = match.groups()
        normalised = _normalise_member_name(raw_path)
        if normalised is None:
            result.add_error("CHECKSUM_PATH", f"{manifest_path}:{line_number} has an unsafe path: {raw_path!r}")
            continue
        if normalised in entries:
            result.add_error("CHECKSUM_DUPLICATE", f"{manifest_path}:{line_number} repeats {normalised}")
            continue
        entries[normalised] = digest.casefold()
    return entries


def _under_forbidden_directory(relative_path: str) -> bool:
    return any(part.casefold() in FORBIDDEN_DIRECTORY_NAMES for part in PurePosixPath(relative_path).parts[:-1])


def _sha256(reader: PackageReader, relative_path: str) -> str:
    digest = hashlib.sha256()
    with reader.open_binary(relative_path) as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_checksums(reader: PackageReader, manifest_path: str, text: str, result: ValidationResult) -> None:
    entries = _parse_checksum_manifest(text, manifest_path, result)
    targets = {
        path
        for path in reader.files
        if path != manifest_path
        and PurePosixPath(path).suffix.casefold() != ".zip"
        and PurePosixPath(path).suffix.casefold() not in VIDEO_EXTENSIONS
        and not _under_forbidden_directory(path)
    }
    entry_paths = set(entries)
    for path in sorted(targets - entry_paths, key=str.casefold):
        result.add_error("CHECKSUM_MISSING", f"manifest does not cover {path}")
    for path in sorted(entry_paths - targets, key=str.casefold):
        if path == manifest_path or PurePosixPath(path).suffix.casefold() == ".zip":
            continue
        result.add_error("CHECKSUM_EXTRA", f"manifest lists a non-deliverable or missing member: {path}")

    matched = 0
    for path in sorted(targets & entry_paths, key=str.casefold):
        actual = _sha256(reader, path)
        if actual != entries[path]:
            result.add_error("CHECKSUM_MISMATCH", f"SHA-256 mismatch for {path}")
        else:
            matched += 1
    result.metrics["checksum_entry_count"] = len(entries)
    result.metrics["checksum_target_count"] = len(targets)
    result.metrics["checksum_match_count"] = matched


def _validate_reader(reader: PackageReader, result: ValidationResult) -> None:
    result.metrics["package_kind"] = reader.kind
    result.metrics["file_count"] = len(reader.files)
    result.metrics["directory_count"] = len(reader.dirs)
    for code, message in reader.setup_errors:
        result.add_error(code, message)

    for directory in sorted(reader.dirs, key=str.casefold):
        if PurePosixPath(directory).name.casefold() in FORBIDDEN_DIRECTORY_NAMES:
            result.add_error("FORBIDDEN_DIRECTORY", f"deliverable contains forbidden directory: {directory}")

    for path in sorted(reader.files, key=str.casefold):
        if PurePosixPath(path).suffix.casefold() in VIDEO_EXTENSIONS:
            result.add_error("FORBIDDEN_VIDEO", f"deliverable contains video file: {path}")

    image_dirs = [directory for directory in reader.dirs if directory.casefold() == "images"]
    if not image_dirs:
        result.add_error("REQUIRED_IMAGES_DIR", "root images directory is missing")

    role_files: dict[str, dict[str, list[str]]] = {
        role: {extension: [] for extension in REQUIRED_EXTENSIONS} for role in ("personal", "team")
    }
    for path in sorted(reader.files, key=str.casefold):
        extension = PurePosixPath(path).suffix.casefold()
        if extension not in REQUIRED_EXTENSIONS:
            continue
        roles = _role_matches(PurePosixPath(path).name)
        if len(roles) > 1:
            result.add_error("AMBIGUOUS_ROLE_FILE", f"file matches personal and team roles: {path}")
            continue
        for role in roles:
            role_files[role][extension].append(path)
    for role in ("personal", "team"):
        for extension in REQUIRED_EXTENSIONS:
            matches = role_files[role][extension]
            if len(matches) != 1:
                result.add_error(
                    "REQUIRED_ROLE_FILE",
                    f"expected exactly one recognisable {role} {extension} file; found {len(matches)}",
                )
    result.metrics["role_files"] = role_files

    html_files = sorted((path for path in reader.files if PurePosixPath(path).suffix.casefold() in {".html", ".htm"}), key=str.casefold)
    if len(html_files) != 1:
        result.add_error("REQUIRED_HTML", f"expected exactly one interactive HTML; found {len(html_files)}")

    root_files = [path for path in reader.files if len(PurePosixPath(path).parts) == 1]
    readmes = sorted((path for path in root_files if README_NAME_RE.match(PurePosixPath(path).name)), key=str.casefold)
    manifests = sorted((path for path in root_files if CHECKSUM_NAME_RE.match(PurePosixPath(path).name)), key=str.casefold)
    if len(readmes) != 1:
        result.add_error("REQUIRED_README", f"expected exactly one root README; found {len(readmes)}")
    if len(manifests) != 1:
        result.add_error("REQUIRED_SHA256SUMS", f"expected exactly one root SHA256SUMS or SHA256SUMS.txt; found {len(manifests)}")

    decoded_text: dict[str, str] = {}
    image_references: list[tuple[str, str]] = []
    for path in sorted(reader.files, key=str.casefold):
        extension = PurePosixPath(path).suffix.casefold()
        if extension in VIDEO_EXTENSIONS or extension == ".zip" or _under_forbidden_directory(path):
            continue
        if extension in TEXT_EXTENSIONS or PurePosixPath(path).name.casefold() in {"readme", "sha256sums"}:
            text = _decode_text(reader.read_bytes(path), path, result)
            if text is None:
                continue
            decoded_text[path] = text
            _scan_forbidden_text(path, text, result)
            if extension == ".md":
                image_references.extend(_markdown_image_references(path, text))
            if extension in {".html", ".htm"}:
                image_references.extend((path, match.group(2)) for match in CSS_IMAGE_RE.finditer(text))
        elif extension == ".docx":
            text = _docx_search_text(reader.read_bytes(path), path, result)
            if text is not None:
                _scan_forbidden_text(path, text, result)
        elif extension == ".pdf":
            _scan_forbidden_text(path, _pdf_search_text(reader.read_bytes(path)), result)

    if len(html_files) == 1 and html_files[0] in decoded_text:
        image_references.extend(_validate_html(html_files[0], decoded_text[html_files[0]], result))
    _validate_image_references(reader, image_references, result)

    if len(manifests) == 1 and manifests[0] in decoded_text:
        _validate_checksums(reader, manifests[0], decoded_text[manifests[0]], result)


def validate_share_package(package: str | Path) -> ValidationResult:
    result = ValidationResult()
    path = Path(package)
    try:
        reader = _open_package(path)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        result.add_error("PACKAGE_OPEN", str(error))
        return result
    with reader:
        _validate_reader(reader, result)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="share-package directory or final .zip")
    parser.add_argument("--json", action="store_true", help="emit the full machine-readable result")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = validate_share_package(args.package)
    if args.json:
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(f"{'PASS' if result.ok else 'REVISE'}: {args.package}")
        print(f"Scope: {VALIDATION_SCOPE}; content, visual, interaction, and full privacy QA remain separate.")
        for error in result.errors:
            print(f"- {error}")
        for warning in result.warnings:
            print(f"- WARNING: {warning}")
    return 0 if result.ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
