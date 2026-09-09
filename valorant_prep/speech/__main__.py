"""Isolated process protocol: python -m valorant_prep.speech request.json result.json."""
import json
import os
from pathlib import Path
import sys

from . import prepare_audio


def main():
    if len(sys.argv) != 3:
        raise SystemExit("Usage: python -m valorant_prep.speech REQUEST_JSON RESULT_JSON")
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
    config = request.get("config") or {}
    project_root = Path(config.get("project_root", Path(__file__).resolve().parents[2])).resolve()
    result_path = Path(sys.argv[2]).resolve()
    if not result_path.is_relative_to(project_root / "work" / "vod-runs"):
        raise SystemExit("Result must be in ignored work/vod-runs")
    result = prepare_audio(request["sources"], request["selections"], Path(request["output_dir"]), config,
                           lambda state: print(json.dumps({"progress": state}), flush=True))
    # Exclusive publish; a failed process cannot replace a previous worker result.
    with result_path.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())


if __name__ == "__main__":
    main()
