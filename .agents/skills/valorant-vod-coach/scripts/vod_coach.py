#!/usr/bin/env python3
"""Single local entrypoint for the VALORANT VOD Coach mechanical workflow.

Commands are delegated with argument arrays and no shell. The entrypoint exposes a
run-state audit so an agent cannot honestly call a partial directory complete.
Individual stage scripts retain their own evidence and capability gates.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


VERSION = "1.0.0"
SCRIPT_DIR = Path(__file__).resolve().parent
STAGES = {
    "capability": "capability_gate.py",
    "probe": "probe_media.py",
    "index": "build_coarse_index.py",
    "ledger": "build_round_ledger.py",
    "candidates": "build_candidate_queue.py",
    "extract": "extract_evidence.py",
    "acceptance": "validate_run.py",
}
PROJECT_ROOT = SCRIPT_DIR.parents[3]
REVIEW_VALIDATION_SCHEMA = "valorant-vod-review-validation.v1"


def _within_run_root(path: Path, project_root: Path) -> bool:
    try:
        candidate = path.resolve(strict=False)
        allowed = (project_root / "work" / "vod-runs").resolve(strict=False)
        return os.path.normcase(os.path.commonpath([str(candidate), str(allowed)])) == os.path.normcase(str(allowed))
    except (OSError, ValueError):
        return False


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as handle:
            temporary = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def _load_report_contract():
    """Load the sibling contract without relying on a caller's sys.path."""
    name = "valorant_vod_report_contract"
    loaded = sys.modules.get(name)
    if loaded is not None:
        return loaded
    module_path = SCRIPT_DIR / "render_report.py"
    spec = importlib.util.spec_from_file_location(name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load report contract: {module_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _same_path(left: str | Path, right: str | Path) -> bool:
    try:
        return os.path.normcase(str(Path(left).resolve(strict=False))) == os.path.normcase(
            str(Path(right).resolve(strict=False))
        )
    except (OSError, ValueError, TypeError):
        return False


def _read_bytes(path: Path) -> bytes:
    with path.open("rb") as handle:
        return handle.read()


def _manifest_binding_errors(
    run_dir: Path,
    manifest: dict[str, Any] | None,
    review: dict[str, Any] | None,
) -> list[str]:
    errors: list[str] = []
    if manifest is None:
        return ["run-manifest.json is missing or invalid"]
    if manifest.get("schema_version") != "valorant-vod-run-manifest.v1":
        errors.append("run manifest schema_version is invalid")
    if manifest.get("run_id") != run_dir.name:
        errors.append("run manifest run_id does not match the run directory")
    if review is None:
        return [*errors, "review.draft.json is missing or invalid"]
    profile = manifest.get("profile")
    if profile != review.get("report_profile"):
        errors.append("review profile does not match the frozen run profile")
    source = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    review_source = review.get("source") if isinstance(review.get("source"), dict) else {}
    canonical_path = source.get("canonical_path")
    review_source_path = review_source.get("source_path")
    if not isinstance(canonical_path, str) or not isinstance(review_source_path, str):
        errors.append("source path binding is incomplete")
    elif not _same_path(canonical_path, review_source_path):
        errors.append("review source_path does not match the frozen source")
    if isinstance(canonical_path, str):
        try:
            current_stat = Path(canonical_path).resolve(strict=True).stat()
            if current_stat.st_size != source.get("size_bytes"):
                errors.append("source size changed since run initialization")
            if current_stat.st_mtime_ns != source.get("mtime_ns"):
                errors.append("source mtime changed since run initialization")
        except OSError as exc:
            errors.append(f"frozen source cannot be stat-verified: {exc}")
    config = manifest.get("config") if isinstance(manifest.get("config"), dict) else {}
    config_path = config.get("path")
    config_hash = config.get("sha256")
    if not isinstance(config_path, str) or not isinstance(config_hash, str):
        errors.append("configuration binding is incomplete")
    else:
        try:
            if _sha256_bytes(_read_bytes(Path(config_path).resolve(strict=True))) != config_hash:
                errors.append("configuration changed since run initialization")
        except OSError as exc:
            errors.append(f"frozen configuration cannot be verified: {exc}")
    return errors


def _expected_validation(
    run_dir: Path,
    manifest: dict[str, Any],
    review: dict[str, Any],
    review_bytes: bytes,
    markdown: str,
) -> dict[str, Any]:
    contract = _load_report_contract()
    source = review["source"]
    reproducibility = review["reproducibility"]
    return {
        "schema_version": REVIEW_VALIDATION_SCHEMA,
        "ok": True,
        "tool_version": VERSION,
        "run_id": manifest["run_id"],
        "profile": manifest["profile"],
        "review_path": "review.draft.json",
        "review_sha256": _sha256_bytes(review_bytes),
        "rendered_report_path": "review.md",
        "rendered_report_sha256": contract.markdown_sha256(markdown),
        "source_vod_id": source["vod_id"],
        "source_path": source["source_path"],
        "source_fingerprint": reproducibility["source_fingerprint"],
        "config_sha256": manifest["config"]["sha256"],
        "schema_sha256": _sha256_bytes(_read_bytes(contract.SCHEMA_PATH)),
    }


def _validation_mismatches(actual: dict[str, Any] | None, expected: dict[str, Any]) -> list[str]:
    if actual is None:
        return ["validation.json is missing or invalid"]
    extra = sorted(set(actual) - set(expected))
    missing = sorted(set(expected) - set(actual))
    mismatches = [key for key in expected if key in actual and actual[key] != expected[key]]
    errors: list[str] = []
    if missing:
        errors.append(f"validation record is missing fields: {', '.join(missing)}")
    if extra:
        errors.append(f"validation record contains unsupported fields: {', '.join(extra)}")
    if mismatches:
        errors.append(f"validation binding mismatch: {', '.join(sorted(mismatches))}")
    return errors


def validate_run_review(project_root: Path, run_dir: Path) -> dict[str, Any]:
    """Check and bind one draft; this does not write the final report."""
    root = project_root.expanduser().resolve(strict=True)
    output = run_dir.expanduser().resolve(strict=True)
    if not _within_run_root(output, root):
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_OUTPUT_PATH",
            "output_written": False,
            "errors": [f"run directory must stay under {root / 'work' / 'vod-runs'}"],
        }
    manifest = _read_json(output / "run-manifest.json")
    review_path = output / "review.draft.json"
    review_bytes: bytes | None = None
    review: dict[str, Any] | None = None
    errors: list[str] = []
    try:
        review_bytes = _read_bytes(review_path)
        loaded = json.loads(review_bytes.decode("utf-8-sig"))
        review = loaded if isinstance(loaded, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"review.draft.json cannot be read: {exc}")
    errors.extend(_manifest_binding_errors(output, manifest, review))
    markdown: str | None = None
    if review is not None:
        try:
            contract = _load_report_contract()
            contract.validate_review(review)
            markdown = contract.render_markdown(review)
        except Exception as exc:
            if exc.__class__.__name__ not in {"ReviewValidationError", "OSError", "JSONDecodeError"}:
                raise
            errors.append(f"review contract failed: {exc}")
    validation_path = output / "validation.json"
    if errors or manifest is None or review is None or review_bytes is None or markdown is None:
        failure = {
            "schema_version": REVIEW_VALIDATION_SCHEMA,
            "ok": False,
            "tool_version": VERSION,
            "errors": errors or ["review validation failed without a classified error"],
        }
        _atomic_json(validation_path, failure)
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_REVIEW_VALIDATION",
            "output_written": True,
            "validation": str(validation_path),
            "errors": failure["errors"],
        }
    expected = _expected_validation(output, manifest, review, review_bytes, markdown)
    _atomic_json(validation_path, expected)
    return {
        "schema_version": "valorant-vod-command-result.v1",
        "status": "PASS",
        "output_written": True,
        "validation": str(validation_path),
        "review_sha256": expected["review_sha256"],
        "rendered_report_sha256": expected["rendered_report_sha256"],
    }


def write_run_report(project_root: Path, run_dir: Path) -> dict[str, Any]:
    """Write the local report for the exact checked draft."""
    root = project_root.expanduser().resolve(strict=True)
    output = run_dir.expanduser().resolve(strict=True)
    if not _within_run_root(output, root):
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_OUTPUT_PATH",
            "output_written": False,
            "errors": [f"run directory must stay under {root / 'work' / 'vod-runs'}"],
        }
    manifest = _read_json(output / "run-manifest.json")
    review_path = output / "review.draft.json"
    validation = _read_json(output / "validation.json")
    try:
        review_bytes = _read_bytes(review_path)
        loaded = json.loads(review_bytes.decode("utf-8-sig"))
        review = loaded if isinstance(loaded, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_REPORT",
            "output_written": False,
            "errors": [f"review.draft.json cannot be read: {exc}"],
        }
    errors = _manifest_binding_errors(output, manifest, review)
    if manifest is None or review is None:
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_REPORT",
            "output_written": False,
            "errors": errors,
        }
    contract = _load_report_contract()
    try:
        contract.validate_review(review)
        markdown = contract.render_markdown(review)
    except Exception as exc:
        if exc.__class__.__name__ != "ReviewValidationError":
            raise
        errors.append(f"review contract failed: {exc}")
        markdown = ""
    if not errors:
        expected = _expected_validation(output, manifest, review, review_bytes, markdown)
        errors.extend(_validation_mismatches(validation, expected))
    if errors:
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_REPORT",
            "output_written": False,
            "errors": errors,
        }
    report_path, report_hash = contract.write_markdown_report(
        review,
        output / "review.md",
        project_root=root,
        input_path=review_path,
    )
    if report_hash != expected["rendered_report_sha256"]:
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_REPORT_INTEGRITY",
            "output_written": True,
            "errors": ["local report hash differs from the checked deterministic render"],
        }
    return {
        "schema_version": "valorant-vod-command-result.v1",
        "status": "PASS",
        "output_written": True,
        "report": str(report_path),
        "sha256": report_hash,
    }


def initialize_run(
    project_root: Path,
    run_dir: Path,
    source: Path,
    profile: str,
    config: Path | None = None,
) -> dict[str, Any]:
    root = project_root.expanduser().resolve(strict=True)
    output = run_dir.expanduser().absolute()
    if not _within_run_root(output, root):
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_OUTPUT_PATH",
            "output_written": False,
            "error": f"run directory must stay under {root / 'work' / 'vod-runs'}",
        }
    if profile not in {"daily-review", "deep-dive"}:
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_PROFILE",
            "output_written": False,
            "error": f"unsupported profile: {profile}",
        }
    source_path = source.expanduser().resolve(strict=True)
    if not source_path.is_file():
        raise ValueError("source must be a file")
    config_path = (
        config.expanduser().resolve(strict=True)
        if config is not None
        else (SCRIPT_DIR.parent / "configs" / f"{profile}.json").resolve(strict=True)
    )
    config_bytes = config_path.read_bytes()
    config_document = json.loads(config_bytes.decode("utf-8-sig"))
    if not isinstance(config_document, dict) or config_document.get("profile") != profile:
        raise ValueError("configuration profile does not match the requested profile")
    output.mkdir(parents=True, exist_ok=True)
    if not _within_run_root(output, root):
        raise ValueError("resolved run directory escaped the governed root")
    manifest_path = output / "run-manifest.json"
    if manifest_path.exists():
        return {
            "schema_version": "valorant-vod-command-result.v1",
            "status": "HOLD_OUTPUT_EXISTS",
            "output_written": False,
            "run_manifest": str(manifest_path),
        }
    source_stat = source_path.stat()
    payload = {
        "schema_version": "valorant-vod-run-manifest.v1",
        "tool_version": VERSION,
        "run_id": output.name,
        "profile": profile,
        "state": "NEW",
        "release_status": "DESIGN_READY",
        "source": {
            "canonical_path": str(source_path),
            "size_bytes": source_stat.st_size,
            "mtime_ns": source_stat.st_mtime_ns,
            "payload_opened": False,
        },
        "config": {
            "path": str(config_path),
            "sha256": _sha256_bytes(config_bytes),
        },
        "gates": [],
        "artifact_index": [],
    }
    _atomic_json(manifest_path, payload)
    return {
        "schema_version": "valorant-vod-command-result.v1",
        "status": "PASS",
        "output_written": True,
        "run_manifest": str(manifest_path),
        "state": "NEW",
        "profile": profile,
    }


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def audit_run(run_dir: Path) -> dict[str, Any]:
    """Return the highest evidenced run state; never create or repair artifacts."""
    checks = {
        "run_manifest": (run_dir / "run-manifest.json").is_file(),
        "source_manifest": (run_dir / "source-manifest.json").is_file(),
        "track_map": (run_dir / "track-map.json").is_file(),
        "capability_report": (run_dir / "capability-report.json").is_file(),
        "coarse_index": (run_dir / "coarse-index.jsonl").is_file(),
        "round_ledger": (run_dir / "round-ledger.jsonl").is_file(),
        "event_candidates": (run_dir / "event-candidates.jsonl").is_file(),
        "review_set": (run_dir / "review-set.json").is_file(),
        "event_windows": (run_dir / "event-windows.jsonl").is_file(),
        "review_draft": (run_dir / "review.draft.json").is_file(),
        "validation": (run_dir / "validation.json").is_file(),
        "report": (run_dir / "review.md").is_file(),
    }
    capability = _read_json(run_dir / "capability-report.json")
    run_manifest = _read_json(run_dir / "run-manifest.json")
    validation = _read_json(run_dir / "validation.json")
    errors: list[str] = []
    warnings: list[str] = []
    expected_validation: dict[str, Any] | None = None
    expected_markdown: str | None = None

    if checks["review_draft"]:
        review_path = run_dir / "review.draft.json"
        review: dict[str, Any] | None = None
        review_bytes: bytes | None = None
        try:
            review_bytes = _read_bytes(review_path)
            loaded = json.loads(review_bytes.decode("utf-8-sig"))
            review = loaded if isinstance(loaded, dict) else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append(f"review.draft.json cannot be read: {exc}")
        errors.extend(_manifest_binding_errors(run_dir, run_manifest, review))
        if review is not None:
            contract = _load_report_contract()
            try:
                contract.validate_review(review)
                expected_markdown = contract.render_markdown(review)
            except (OSError, contract.ReviewValidationError) as exc:
                errors.append(f"review contract failed: {exc}")
        if (
            not errors
            and run_manifest is not None
            and review is not None
            and review_bytes is not None
            and expected_markdown is not None
        ):
            expected_validation = _expected_validation(
                run_dir, run_manifest, review, review_bytes, expected_markdown
            )

    if not run_dir.is_dir() or not any(checks.values()):
        state = "NEW"
    elif checks["run_manifest"] and not any(
        checks[name] for name in ("capability_report", "source_manifest", "track_map")
    ):
        state = "NEW"
    elif capability and capability.get("status") == "HOLD_MEDIA_RUNTIME":
        state = "HOLD_MEDIA_RUNTIME"
        if not (checks["source_manifest"] and checks["track_map"]):
            errors.append("runtime is held and the metadata probe did not complete")
    elif not (checks["source_manifest"] and checks["track_map"]):
        state = "INCOMPLETE_PROBE"
        errors.append("source-manifest.json and track-map.json must appear together")
    elif not checks["coarse_index"]:
        state = "SOURCE_READY"
    elif not checks["round_ledger"]:
        state = "INDEXED"
    elif not (checks["event_candidates"] and checks["review_set"]):
        state = "INCOMPLETE_COVERAGE"
        errors.append("round ledger requires a complete candidate queue and review set")
    elif not checks["event_windows"]:
        state = "COVERAGE_CONFIRMED"
    elif not checks["review_draft"]:
        state = "EVIDENCE_READY"
    elif errors:
        state = "FAILED_REVIEW_VALIDATION"
    elif not checks["validation"]:
        state = "REVIEW_DRAFTED"
    elif expected_validation is None:
        state = "FAILED_REVIEW_VALIDATION"
    elif validation_errors := _validation_mismatches(validation, expected_validation):
        state = "FAILED_REVIEW_VALIDATION"
        errors.extend(validation_errors)
    elif not checks["report"]:
        state = "REPORT_DATA_CHECKED"
    else:
        try:
            report_bytes = _read_bytes(run_dir / "review.md")
            expected_bytes = expected_markdown.encode("utf-8") if expected_markdown is not None else b""
            if report_bytes != expected_bytes:
                state = "FAILED_REPORT_INTEGRITY"
                errors.append("review.md is not the exact deterministic render covered by validation.json")
            elif _sha256_bytes(report_bytes) != expected_validation["rendered_report_sha256"]:
                state = "FAILED_REPORT_INTEGRITY"
                errors.append("review.md hash does not match validation.json")
            else:
                state = "REPORT_READY"
        except OSError as exc:
            state = "FAILED_REPORT_INTEGRITY"
            errors.append(f"review.md cannot be read: {exc}")

    if checks["report"] and state != "REPORT_READY" and not any(
        "review.md" in item for item in errors
    ):
        errors.append("review.md exists without a complete validation binding")
    if not checks["run_manifest"] and any(
        checks[name] for name in checks if name != "run_manifest"
    ):
        warnings.append("run-manifest.json is missing; profile/config provenance is not independently auditable")
    return {
        "schema_version": "valorant-vod-run-audit.v1",
        "tool_version": VERSION,
        "run_dir": str(run_dir.resolve()),
        "state": state,
        "profile": run_manifest.get("profile") if run_manifest else None,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def _dispatch(command: str, arguments: list[str]) -> int:
    script = SCRIPT_DIR / STAGES[command]
    if not script.is_file():
        print(json.dumps({"status": "HOLD", "error": f"missing stage script: {script}"}), file=sys.stderr)
        return 2
    completed = subprocess.run(
        [sys.executable, str(script), *arguments],
        stdin=subprocess.DEVNULL,
        shell=False,
        check=False,
    )
    return completed.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["init", "status", "validate", "report", *STAGES])
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command == "init":
        init_parser = argparse.ArgumentParser(prog="vod_coach.py init")
        init_parser.add_argument("--project-root", required=True, type=Path)
        init_parser.add_argument("--run-dir", required=True, type=Path)
        init_parser.add_argument("--source", required=True, type=Path)
        init_parser.add_argument("--profile", required=True, choices=["daily-review", "deep-dive"])
        init_parser.add_argument("--config", type=Path)
        init_args = init_parser.parse_args(args.arguments)
        try:
            result = initialize_run(
                init_args.project_root, init_args.run_dir, init_args.source,
                init_args.profile, init_args.config
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            result = {
                "schema_version": "valorant-vod-command-result.v1",
                "status": "HOLD_INIT",
                "output_written": False,
                "error": str(exc),
            }
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if result["status"] == "PASS" else 2
    if args.command == "status":
        status_parser = argparse.ArgumentParser(prog="vod_coach.py status")
        status_parser.add_argument("--run-dir", required=True, type=Path)
        status_args = status_parser.parse_args(args.arguments)
        result = audit_run(status_args.run_dir)
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if not result["errors"] else 1
    if args.command in {"validate", "report"}:
        action_parser = argparse.ArgumentParser(prog=f"vod_coach.py {args.command}")
        action_parser.add_argument("--project-root", required=True, type=Path)
        action_parser.add_argument("--run-dir", required=True, type=Path)
        action_args = action_parser.parse_args(args.arguments)
        try:
            if args.command == "validate":
                result = validate_run_review(action_args.project_root, action_args.run_dir)
            else:
                result = write_run_report(action_args.project_root, action_args.run_dir)
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            result = {
                "schema_version": "valorant-vod-command-result.v1",
                "status": f"HOLD_{args.command.upper()}",
                "output_written": False,
                "errors": [str(exc)],
            }
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if result["status"] == "PASS" else 2
    return _dispatch(args.command, args.arguments)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
