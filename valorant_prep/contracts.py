"""Small explicit contracts; no game observations are fabricated from form input."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

DESIGN_VERSION = "player-assisted-review.v1.1"
HANDOFF_SCHEMA = "valorant-analysis-handoff.v1"
SIDES = {"ATTACK", "DEFENSE", "UNKNOWN"}
PHASES = {"FIRST_HALF", "SECOND_HALF", "OVERTIME", "UNKNOWN"}
MEDIA_SUFFIXES = {".mkv", ".mp4", ".mov", ".avi", ".webm", ".m4v"}


class PrepError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def fingerprint(path: Path):
    st = path.stat()
    return {"size_bytes": st.st_size, "mtime_ns": st.st_mtime_ns}


def within(path: Path, root: Path):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise PrepError("INVALID_ID", "资料标识无效。")
    return value


def atomic_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def default_context():
    return {
        "map": {"id": "UNKNOWN", "label": "不确定", "status": "UNKNOWN"},
        "participants": [
            {"participant_id": f"{team}-{slot:02}", "team": team, "slot": slot,
             "agent_id": "UNKNOWN", "agent_label": "不确定", "is_self": False}
            for team in ("ally", "enemy") for slot in range(1, 6)
        ],
        "initial_side": "UNKNOWN", "half_states": {"first": "UNKNOWN", "second": "UNKNOWN"},
        "recording_start_state": {role: {"phase": "UNKNOWN", "side": "UNKNOWN"}
                                  for role in ("pov", "replay")},
        "side_change_hints": [], "recording_audio": {"self_mic": "UNKNOWN", "team_voice": "UNKNOWN"},
        "focus": "", "requested_output": "个人复盘与训练计划；配对回放另含团队战术复盘",
    }


def validate_context(raw):
    if not isinstance(raw, dict):
        raise PrepError("INVALID_CONTEXT", "比赛资料必须是对象。")
    c = default_context()
    for key in c:
        if key in raw:
            c[key] = copy.deepcopy(raw[key])
    if not isinstance(c["map"], dict) or not isinstance(c["map"].get("id"), str):
        raise PrepError("INVALID_MAP", "请选择地图或保留不确定。")
    if len(str(c["map"].get("label", ""))) > 100:
        raise PrepError("INVALID_MAP", "地图名称过长。")
    c["map"]["status"] = "UNKNOWN" if c["map"]["id"] == "UNKNOWN" else "USER_DECLARED"
    expected = {p["participant_id"]: p for p in default_context()["participants"]}
    if not isinstance(c["participants"], list) or len(c["participants"]) != 10:
        raise PrepError("INVALID_ROSTER", "名单需要我方、对方各五个位置；英雄可保留未知。")
    seen, self_count = set(), 0
    for p in c["participants"]:
        if not isinstance(p, dict) or p.get("participant_id") not in expected:
            raise PrepError("INVALID_ROSTER", "参赛者标识无效。")
        pid = p["participant_id"]
        fixed = expected[pid]
        if pid in seen or p.get("team") != fixed["team"] or p.get("slot") != fixed["slot"]:
            raise PrepError("INVALID_ROSTER", "名单位置和队伍标识必须稳定。")
        seen.add(pid)
        if not isinstance(p.get("is_self"), bool):
            raise PrepError("INVALID_SELF", "录制者选择无效。")
        if p["is_self"]:
            self_count += 1
            if p["team"] != "ally":
                raise PrepError("INVALID_SELF", "录制者应在我方名单中。")
        if not isinstance(p.get("agent_id"), str) or len(p["agent_id"]) > 100:
            raise PrepError("INVALID_AGENT", "英雄选择无效。")
        if len(str(p.get("agent_label", ""))) > 100:
            raise PrepError("INVALID_AGENT", "英雄名称过长。")
        p["identity_source"] = "USER_DECLARED" if p["agent_id"] != "UNKNOWN" else "UNKNOWN"
    if self_count > 1:
        raise PrepError("INVALID_SELF", "只能选择一位录制者。")
    if c["initial_side"] not in SIDES or not isinstance(c["half_states"], dict):
        raise PrepError("INVALID_SIDE", "攻守状态无效。")
    for half in ("first", "second"):
        if c["half_states"].get(half) not in SIDES:
            raise PrepError("INVALID_SIDE", "请分别确认上下半场，或选择不确定。")
    if (c["initial_side"] != "UNKNOWN" and c["half_states"]["first"] != "UNKNOWN"
            and c["initial_side"] != c["half_states"]["first"]):
        raise PrepError("CONFLICTING_SIDE", "第一回合攻守与上半场声明不一致，请核对或保留不确定。")
    if not isinstance(c["recording_start_state"], dict):
        raise PrepError("INVALID_START", "录像开始状态无效。")
    for role in ("pov", "replay"):
        s = c["recording_start_state"].setdefault(role, {"phase": "UNKNOWN", "side": "UNKNOWN"})
        if not isinstance(s, dict) or s.get("phase") not in PHASES or s.get("side") not in SIDES:
            raise PrepError("INVALID_START", "录像开头的半场和攻守状态无效。")
        if s.get("round") not in (None, "") and (not isinstance(s["round"], int) or not 1 <= s["round"] <= 999):
            raise PrepError("INVALID_ROUND", "回合数应为正整数或留空。")
    if not isinstance(c["side_change_hints"], list) or len(c["side_change_hints"]) > 100:
        raise PrepError("INVALID_HINTS", "额外换边提示无效。")
    if not isinstance(c["recording_audio"], dict):
        raise PrepError("INVALID_AUDIO_CONTEXT", "录音情况无效。")
    if not isinstance(c["focus"], str) or len(c["focus"]) > 10000:
        raise PrepError("INVALID_FOCUS", "复盘关注点请控制在一万字以内。")
    if not isinstance(c["requested_output"], (str, dict)):
        raise PrepError("INVALID_OUTPUT", "报告请求无效。")
    c["field_provenance"] = {k: "USER_DECLARED" for k in c if k != "field_provenance"}
    c["field_provenance"]["map"] = c["map"]["status"]
    c["field_provenance"]["initial_side"] = "UNKNOWN" if c["initial_side"] == "UNKNOWN" else "USER_DECLARED"
    c["schema_version"] = "valorant-match-context.v1"
    return c
