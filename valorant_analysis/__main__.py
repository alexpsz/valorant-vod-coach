"""Common CLI; manual harness commands are the primary entry point."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from valorant_prep.contracts import PrepError


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(__file__).resolve().parents[1]
    if argv and not argv[0].startswith("api-") and argv[0] not in ("--help", "-h"):
        from .harness_cli import main as harness_main
        return harness_main(argv, project_root=root)
    parser = argparse.ArgumentParser(description="Shared VOD analysis tools. Manual: start, status, packet, check, case-submit, case-check, case-report, evidence-request, evidence-execute, evidence-status, evidence-page, evidence-result, case-stop, freeze-pov, open-replay, content-review. Shared-run API: decision-api-prepare, decision-api-execute. Evaluation: python -m valorant_analysis.evaluation --help. Use COMMAND --help for details.")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("api-profiles", help="List configured local model profiles (no credentials)")
    probe = sub.add_parser("api-probe", help="Explicit synthetic protocol probe; may incur provider charges")
    probe.add_argument("--profile", required=True)
    probe.add_argument("--allow-cloud", action="store_true")
    prepare = sub.add_parser("api-prepare", help="Locally prepare a bounded POV case and transfer plan; no network")
    prepare.add_argument("--handoff", required=True, type=Path)
    prepare.add_argument("--profile", required=True)
    prepare.add_argument("--start-ms", required=True, type=int)
    prepare.add_argument("--end-ms", required=True, type=int)
    prepare.add_argument("--stream", required=True, type=int)
    prepare.add_argument("--fps", type=int, choices=(4, 8), default=4)
    prepare.add_argument("--ffmpeg")
    prepare.add_argument("--ffprobe")
    execute = sub.add_parser("api-run", help="Execute the exact approved image/context plan, at most two model calls")
    execute.add_argument("--run", required=True, type=Path)
    execute.add_argument("--plan-sha256", required=True)
    execute.add_argument("--approve-images-and-context", action="store_true")
    execute.add_argument("--allow-cloud", action="store_true")
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        from .case_api import public_profiles, probe_profile, prepare_case, execute_case
        if args.command == "api-profiles":
            result = {"profiles": public_profiles(root)}
        elif args.command == "api-probe":
            result = probe_profile(root, args.profile, allow_cloud=args.allow_cloud)
        elif args.command == "api-prepare":
            result = prepare_case(root, args.handoff, profile_id=args.profile, start_ms=args.start_ms,
                end_ms=args.end_ms, video_stream_index=args.stream, sampling_fps=args.fps,
                tools={k: getattr(args, k) for k in ("ffmpeg", "ffprobe") if getattr(args, k)})
        else:
            result = execute_case(root, args.run, plan_sha256=args.plan_sha256,
                approve_transfer=args.approve_images_and_context, allow_cloud=args.allow_cloud)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if str(result.get("state", result.get("status", ""))).startswith("HOLD") else 0
    except PrepError as exc:
        print(json.dumps({"status": exc.code, "detail": exc.message}, ensure_ascii=False))
        return 2
    except Exception:
        print(json.dumps({"status": "HOLD_ANALYSIS", "detail": "Operation incomplete; inspect the local run and configuration."}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
