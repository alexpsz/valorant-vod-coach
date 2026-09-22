"""Portable deterministic CLI usable from Codex, Antigravity and Claude Code."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from valorant_prep.contracts import PrepError
from .contracts import AnalysisError, HARNESSES, SCOPES, read_json, work_path
from .runtime import (DEFAULT_ROOT, check_run, create_packet, freeze_pov, load_run,
                      open_replay, record_content_review, start_run)


def parser():
    p = argparse.ArgumentParser(description="Shared coaching evidence harness. Only explicitly approved decision-api-execute can call a model; all other commands are local.")
    p.add_argument("--project-root", type=Path, help="Actual public product checkout; defaults to this installation")
    commands = p.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start", help="Validate exact frozen preparation and start an analysis run")
    start.add_argument("--handoff", required=True, help="Absolute analysis-handoff.json path")
    start.add_argument("--harness", choices=sorted(HARNESSES), default="generic")
    start.add_argument("--scope", choices=sorted(SCOPES), help="Explicit scope only; paired input defaults to full paired-complete-share")
    start.add_argument("--replay-exposed", action="store_true", help="Disclose already-seen replay/prior paired reports")
    status = commands.add_parser("status", help="Read run phase, gaps and pending responsibilities")
    status.add_argument("--run", required=True)
    packet = commands.add_parser("packet", help="Register bounded source-timed frames and optional typed claims")
    packet.add_argument("--run", required=True)
    packet.add_argument("--request", required=True, help="Local JSON: packet_id, source_id, window_ms, ledger_paths; optional source_manifest_path/video_stream_index/claims/gaps")
    check = commands.add_parser("check", help="Verify sources, rules, packet hashes, citations and reviewed revisions; not gameplay acceptance")
    check.add_argument("--run", required=True)
    freeze = commands.add_parser("freeze-pov", help="Freeze actual POV judgment before replay access")
    freeze.add_argument("--run", required=True)
    freeze.add_argument("--assessment", required=True, help="Local JSON containing all reviewed packet_ids and substantive judgment")
    replay = commands.add_parser("open-replay", help="Open replay phase after the frozen POV receipt is verified")
    replay.add_argument("--run", required=True)
    review = commands.add_parser("content-review", help="Record actual final revision review; does not certify package acceptance")
    review.add_argument("--run", required=True)
    review.add_argument("--review", required=True, help="JSON reviewer, artifact_paths and three content decisions with findings")
    for name, flag, description in (
        ("case-submit", "case", "Validate and append an immutable decision-case revision"),
        ("evidence-request", "request", "Record a specific causal question and bounded source window"),
        ("evidence-result", "result", "Record extraction, availability or an actual page-view declaration"),
        ("evidence-page", "request", "Return a bounded PTS-sorted image page; paths are not proof of viewing"),
        ("case-stop", "request", "Record why this case stops and which dependencies remain unresolved"),
        ("decision-api-prepare", "request", "Prepare an exact shared-run API step and transfer plan locally"),
    ):
        command = commands.add_parser(name, help=description)
        command.add_argument("--run", required=True)
        command.add_argument("--" + flag, required=True, help="Absolute local JSON under ignored work/vod-runs")
    cases = commands.add_parser("case-check", help="Verify case dependencies and revisions; no semantic certification")
    cases.add_argument("--run", required=True)
    report = commands.add_parser("case-report", help="Render one registered case revision locally; no coaching certification")
    report.add_argument("--run", required=True)
    report.add_argument("--case-id", required=True)
    pending = commands.add_parser("evidence-status", help="Read one question and its extraction/delivery results")
    pending.add_argument("--run", required=True)
    pending.add_argument("--request-id", required=True)
    media = commands.add_parser("evidence-execute", help="Execute one registered dense/native question locally, with no automatic retry")
    media.add_argument("--run", required=True)
    media.add_argument("--request-id", required=True)
    media.add_argument("--stream", required=True, type=int)
    media.add_argument("--fps", type=int, choices=(4, 8), default=4)
    media.add_argument("--ffmpeg")
    media.add_argument("--ffprobe")
    api = commands.add_parser("decision-api-execute", help="Explicitly approve one exact prepared model step; provider charges may apply")
    api.add_argument("--run", required=True)
    api.add_argument("--step-id", required=True)
    api.add_argument("--plan-sha256", required=True)
    api.add_argument("--approve-transfer", action="store_true")
    api.add_argument("--allow-cloud", action="store_true")
    return p


def main(argv=None, project_root=None):
    args = parser().parse_args(argv)
    root = Path(args.project_root or project_root or DEFAULT_ROOT).resolve()
    try:
        if args.command == "start":
            result = start_run(args.handoff, root, harness=args.harness, scope=args.scope,
                               replay_exposed=args.replay_exposed)
        elif args.command == "status":
            from .decision_runtime import case_snapshot
            state = load_run(args.run, root)
            result = {k: state[k] for k in ("run_path", "execution_mode", "harness", "scope", "analysis_status", "phase", "preparation_gaps", "packets", "pov_assessment", "content_reviews")}
            result["coaching_acceptance"] = "NOT_ASSESSED"
            result["decision_cases"] = case_snapshot(state)
            result["next_action"] = ("Inspect POV navigation and causal windows, record evidence packets and actual judgment before replay."
                if state["phase"] == "POV" else "Preserve separate source clocks, shared claims and actual report content review.")
        elif args.command == "packet":
            result = create_packet(args.run, read_json(work_path(args.request, root)), root)
        elif args.command == "check":
            result = check_run(args.run, root)
        elif args.command == "freeze-pov":
            result = freeze_pov(args.run, args.assessment, root)
        elif args.command == "open-replay":
            result = open_replay(args.run, root)
        elif args.command == "content-review":
            result = record_content_review(args.run, read_json(work_path(args.review, root)), root)
        elif args.command in {"case-submit", "case-check", "evidence-request", "evidence-result", "evidence-page", "case-stop", "evidence-status"}:
            from . import decision_runtime as decisions
            if args.command == "case-check":
                result = decisions.check_cases(args.run, root)
            elif args.command == "evidence-status":
                result = decisions.get_evidence_request(args.run, args.request_id, root)
            else:
                name, flag = {"case-submit": ("submit_case", "case"), "evidence-request": ("request_evidence", "request"),
                    "evidence-result": ("record_evidence_result", "result"), "evidence-page": ("evidence_page", "request"),
                    "case-stop": ("stop_case", "request")}[args.command]
                result = getattr(decisions, name)(args.run, read_json(work_path(getattr(args, flag), root)), root)
        elif args.command == "case-report":
            from .decision_report import write_case_report
            result = write_case_report(args.run, args.case_id, root)
        elif args.command == "evidence-execute":
            from .decision_media import execute_evidence
            result = execute_evidence(args.run, args.request_id, root, video_stream_index=args.stream,
                sampling_fps=args.fps, tools={k: getattr(args, k) for k in ("ffmpeg", "ffprobe") if getattr(args, k)})
        elif args.command == "decision-api-prepare":
            from .decision_api import prepare_step
            result = prepare_step(args.run, read_json(work_path(args.request, root)), root)
        else:
            from .decision_api import execute_step
            result = execute_step(args.run, args.step_id, plan_sha256=args.plan_sha256,
                approve_transfer=args.approve_transfer, allow_cloud=args.allow_cloud, project_root=root)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 3 if any(str(result.get(key, "")).startswith("HOLD") for key in ("status", "state")) else 0
    except (AnalysisError, PrepError, OSError, ValueError, KeyError, TypeError, AttributeError, ImportError) as exc:
        print(json.dumps({"status": getattr(exc, "code", "HOLD_ANALYSIS_INPUT"), "errors": [str(exc)],
                          "coaching_acceptance": "NOT_ASSESSED"}, ensure_ascii=False))
        return 3


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
