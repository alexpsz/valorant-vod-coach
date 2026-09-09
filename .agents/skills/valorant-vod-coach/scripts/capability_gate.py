#!/usr/bin/env python3
"""Fail-closed discovery for the local VALORANT VOD media runtime.

Discovery order is deliberately fixed:

1. explicit executable path;
2. the project's ``.tools`` directory;
3. ``FFMPEG_HOME`` (for FFmpeg-family binaries);
4. ``PATH``.

Nothing is downloaded or installed.  The gate proves only that the selected
executables can start and report a version; release-level timing calibration is
a separate acceptance concern.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence


SCHEMA_VERSION = "valorant-media-runtime-capability.v1"
TOOL_VERSION = "1.0.0"
STATUS_PASS = "PASS"
STATUS_HOLD_RUNTIME = "HOLD_MEDIA_RUNTIME"
STATUS_MISSING = "HOLD_DEPENDENCY_MISSING"
STATUS_UNUSABLE = "HOLD_DEPENDENCY_UNUSABLE"
STATUS_HOLD_OUTPUT = "HOLD_OUTPUT_PATH"
REQUIRED_TOOLS = ("ffmpeg", "ffprobe")
OPTIONAL_TOOLS = ("mkvmerge",)
DISCOVERY_ORDER = ("explicit", "project_dot_tools", "FFMPEG_HOME", "PATH")


@dataclass(frozen=True)
class Candidate:
    path: Path
    source: str


def default_project_root() -> Path:
    """Return the project root for ``.agents/skills/.../scripts``."""

    return Path(__file__).absolute().parents[4]


def is_within_run_root(path: Path, project_root: Path) -> bool:
    """Resolve existing ancestors and enforce the ignored run-output boundary."""

    try:
        resolved_path = path.resolve(strict=False)
        resolved_root = (project_root / "work" / "vod-runs").resolve(strict=False)
        return os.path.normcase(os.path.commonpath([str(resolved_path), str(resolved_root)])) == os.path.normcase(
            str(resolved_root)
        )
    except (OSError, ValueError):
        return False


def _executable_name(tool: str) -> str:
    return f"{tool}.exe" if os.name == "nt" else tool


def _normalized_path_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _existing_candidate(path: Path) -> bool:
    try:
        return path.is_file()
    except PermissionError:
        # A Windows execution alias/reparse point can be launchable while a
        # sandboxed stat is denied.  Invocation is the final capability gate.
        return True


def candidate_paths(
    tool: str,
    *,
    explicit_path: Optional[str],
    project_root: Path,
    environ: Optional[Mapping[str, str]] = None,
    path_finder: Any = shutil.which,
) -> list[Candidate]:
    """Return de-duplicated candidates in the policy-mandated order."""

    env = os.environ if environ is None else environ
    executable = _executable_name(tool)
    candidates: list[Candidate] = []

    if explicit_path:
        candidates.append(Candidate(Path(explicit_path).expanduser().absolute(), "explicit"))

    dot_tools = project_root / ".tools"
    project_candidates = (
        dot_tools / executable,
        dot_tools / "bin" / executable,
        dot_tools / "ffmpeg" / "bin" / executable,
        dot_tools / "FFmpeg" / "bin" / executable,
        dot_tools / "MKVToolNix" / executable,
    )
    candidates.extend(
        Candidate(path.absolute(), "project_dot_tools")
        for path in project_candidates
        if _existing_candidate(path)
    )

    if tool in REQUIRED_TOOLS:
        ffmpeg_home = env.get("FFMPEG_HOME")
        if ffmpeg_home:
            home = Path(ffmpeg_home).expanduser()
            home_candidates = (home / executable, home / "bin" / executable)
            candidates.extend(
                Candidate(path.absolute(), "FFMPEG_HOME")
                for path in home_candidates
                if _existing_candidate(path)
            )

    discovered = path_finder(tool)
    if discovered:
        candidates.append(Candidate(Path(discovered).absolute(), "PATH"))

    unique: list[Candidate] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = _normalized_path_key(candidate.path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def _version_args(tool: str) -> list[str]:
    return ["--version"] if tool == "mkvmerge" else ["-version"]


def _first_nonempty_line(stdout: bytes, stderr: bytes) -> Optional[str]:
    for raw in (stdout, stderr):
        text = raw.decode("utf-8", errors="replace")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped:
                return stripped[:500]
    return None


def probe_candidate(tool: str, candidate: Candidate, timeout_seconds: int = 10) -> dict[str, Any]:
    """Start one executable with its version-only argument."""

    command = [str(candidate.path), *_version_args(tool)]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            check=False,
            timeout=timeout_seconds,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired:
        return {
            "path": str(candidate.path),
            "source": candidate.source,
            "status": STATUS_UNUSABLE,
            "detail": "Version probe timed out.",
        }
    except OSError as exc:
        return {
            "path": str(candidate.path),
            "source": candidate.source,
            "status": STATUS_UNUSABLE,
            "detail": f"Executable could not be started: {exc}",
        }

    version_line = _first_nonempty_line(completed.stdout, completed.stderr)
    if completed.returncode != 0:
        return {
            "path": str(candidate.path),
            "source": candidate.source,
            "status": STATUS_UNUSABLE,
            "return_code": completed.returncode,
            "detail": version_line or "Version probe returned no diagnostic text.",
        }
    return {
        "path": str(candidate.path),
        "source": candidate.source,
        "status": STATUS_PASS,
        "return_code": completed.returncode,
        "version_line": version_line,
    }


def discover_tool(
    tool: str,
    *,
    explicit_path: Optional[str],
    project_root: Path,
    environ: Optional[Mapping[str, str]] = None,
    path_finder: Any = shutil.which,
    timeout_seconds: int = 10,
) -> dict[str, Any]:
    candidates = candidate_paths(
        tool,
        explicit_path=explicit_path,
        project_root=project_root,
        environ=environ,
        path_finder=path_finder,
    )
    attempts: list[dict[str, Any]] = []
    selected: Optional[dict[str, Any]] = None
    for candidate in candidates:
        attempt = probe_candidate(tool, candidate, timeout_seconds)
        attempts.append(attempt)
        if attempt["status"] == STATUS_PASS:
            selected = attempt
            break

    if selected is None:
        status = STATUS_UNUSABLE if attempts else STATUS_MISSING
        detail = (
            "Candidates were found, but none passed the version probe."
            if attempts
            else "No candidate was found; no download or installation was attempted."
        )
        return {
            "tool": tool,
            "required": tool in REQUIRED_TOOLS,
            "status": status,
            "selected_path": None,
            "selected_source": None,
            "version_line": None,
            "detail": detail,
            "attempts": attempts,
        }

    return {
        "tool": tool,
        "required": tool in REQUIRED_TOOLS,
        "status": STATUS_PASS,
        "selected_path": selected["path"],
        "selected_source": selected["source"],
        "version_line": selected.get("version_line"),
        "detail": "Executable launch and version probe passed.",
        "attempts": attempts,
    }


def discover_runtime(
    *,
    project_root: Optional[str | os.PathLike[str]] = None,
    ffmpeg_path: Optional[str] = None,
    ffprobe_path: Optional[str] = None,
    mkvmerge_path: Optional[str] = None,
    environ: Optional[Mapping[str, str]] = None,
    path_finder: Any = shutil.which,
    timeout_seconds: int = 10,
) -> dict[str, Any]:
    root = (
        Path(project_root).expanduser().absolute()
        if project_root is not None
        else default_project_root()
    )
    explicit = {
        "ffmpeg": ffmpeg_path,
        "ffprobe": ffprobe_path,
        "mkvmerge": mkvmerge_path,
    }
    tools: dict[str, dict[str, Any]] = {}
    for tool in (*REQUIRED_TOOLS, *OPTIONAL_TOOLS):
        tools[tool] = discover_tool(
            tool,
            explicit_path=explicit[tool],
            project_root=root,
            environ=environ,
            path_finder=path_finder,
            timeout_seconds=timeout_seconds,
        )

    required_ready = all(tools[name]["status"] == STATUS_PASS for name in REQUIRED_TOOLS)
    status = STATUS_PASS if required_ready else STATUS_HOLD_RUNTIME
    missing_or_unusable = [
        name for name in REQUIRED_TOOLS if tools[name]["status"] != STATUS_PASS
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "status": status,
        "project_root": str(root),
        "discovery_order": list(DISCOVERY_ORDER),
        "policy": {
            "local_only": True,
            "automatic_download": False,
            "automatic_install": False,
            "network_required": False,
            "source_mutation_allowed": False,
        },
        "tools": tools,
        "required_tools_not_ready": missing_or_unusable,
        "release_boundary": {
            "executable_gate": status,
            "timing_calibration": "NOT_ASSESSED",
            "note": (
                "This gate proves executable availability only. Do not claim "
                "MEDIA_RUNTIME_READY until the project acceptance protocol's "
                "timing fixtures pass."
            ),
        },
    }


def atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as handle:
            temporary_name = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    finally:
        if temporary_name and os.path.exists(temporary_name):
            os.unlink(temporary_name)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Probe the approved local media runtime.")
    parser.add_argument("--project-root")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--mkvmerge")
    parser.add_argument("--output", help="Optional UTF-8 JSON result path")
    parser.add_argument("--timeout-seconds", type=int, default=10)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.timeout_seconds < 1:
        print(json.dumps({"status": STATUS_HOLD_RUNTIME, "error": "timeout must be positive"}), file=sys.stderr)
        return 2
    report = discover_runtime(
        project_root=arguments.project_root,
        ffmpeg_path=arguments.ffmpeg,
        ffprobe_path=arguments.ffprobe,
        mkvmerge_path=arguments.mkvmerge,
        timeout_seconds=arguments.timeout_seconds,
    )
    if arguments.output:
        output_path = Path(arguments.output).expanduser().absolute()
        project_root = (
            Path(arguments.project_root).expanduser().absolute()
            if arguments.project_root
            else default_project_root()
        )
        if not is_within_run_root(output_path, project_root):
            print(
                json.dumps(
                    {
                        "schema_version": "valorant-media-command-result.v1",
                        "status": STATUS_HOLD_OUTPUT,
                        "output_written": False,
                        "error": f"output must stay under the project run root: {project_root / 'work' / 'vod-runs'}",
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
        try:
            atomic_write_json(output_path, report)
        except OSError as exc:
            print(
                json.dumps(
                    {
                        "schema_version": "valorant-media-command-result.v1",
                        "status": STATUS_HOLD_RUNTIME,
                        "output_written": False,
                        "error": f"Cannot write capability report: {exc}",
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
            )
            return 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == STATUS_PASS else 3


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
