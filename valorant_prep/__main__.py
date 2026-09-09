"""Run with `python -m valorant_prep`; no package installation is necessary."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(description="Local VALORANT preparation and manual Agent handoff")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="Start loopback web preparation UI")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--config", type=Path)
    serve.add_argument("--open", action="store_true")
    validate = sub.add_parser("validate-handoff", help="Read-only frozen handoff check")
    validate.add_argument("path", type=Path)
    doctor = sub.add_parser("doctor", help="Inspect local media/audio capabilities without downloading")
    doctor.add_argument("--config", type=Path)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    if args.command == "validate-handoff":
        from .handoff import validate_handoff
        result = validate_handoff(args.path, root)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "PASS" else 2
    config_path = getattr(args, "config", None) or root / "config/prep.local.json"
    config = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.is_file() else {}
    if args.command == "doctor":
        from .server import runtime_capabilities
        print(json.dumps(runtime_capabilities(root, config), ensure_ascii=False, indent=2))
        return 0
    if args.command not in ("serve", None):
        parser.error("Unknown command")
    # One mutable repository has one preparation writer, including across ports.
    lock_path = root / "work/vod-runs/prep-server.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = lock_path.open("a+b")
    if lock_path.stat().st_size == 0:
        lock.write(b"0")
        lock.flush()
    lock.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("本项目已有资料准备器运行，请使用已有页面。", file=sys.stderr)
        lock.close()
        return 2
    from .server import LocalServer
    server = None
    try:
        server = LocalServer(("127.0.0.1", getattr(args, "port", 8765)), root, config)
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"Local preparation UI: {url}\nAI analysis: NOT_STARTED", flush=True)
        if getattr(args, "open", False):
            import webbrowser
            webbrowser.open(url)
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        if server:
            server.server_close()
        lock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
