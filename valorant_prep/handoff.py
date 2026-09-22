"""Atomic, immutable local handoffs and a read-only Agent consumption gate."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .contracts import DESIGN_VERSION, HANDOFF_SCHEMA, PrepError, atomic_json, fingerprint, now, within
from .media import verify_source

ARTIFACTS = ("match-context", "sources", "audio-manifest", "speech-segments", "speaker-annotations", "speaker-map")
OPTIONAL_ARTIFACTS = ("audio-timing-review",)
PENDING = ["视频定位与关键窗口检查", "回合、阵容、资源与攻守核查", "第一视角信息边界评估",
           "可选回放的独立事件对齐", "沟通内容与战术因果解释", "教练报告、训练计划与适用 QA"]


def gap_message(gap):
    if not isinstance(gap, dict):
        return str(gap)
    labels = {"NOT_PROCESSED": "音频尚未处理", "UNKNOWN_MAP": "地图尚未确认", "UNKNOWN_SELF": "录制者尚未确认",
              "PARTIAL_ROSTER": "部分阵容尚未确认", "UNRESOLVED_SPEAKERS": "部分声音身份尚未确认",
              "PROPAGATION_POLICY_UNVALIDATED": "自动声音匹配尚未通过真实留出样本验收，具名分析需保留限制",
              "USER_SKIPPED_AUDIO": "已选择暂不处理音频", "LOCAL_MODEL_PATH_NOT_CONFIGURED": "所需本地模型尚未配置",
              "SOURCE_AUDIO_NOT_SELECTED": "该录像音轨未纳入本次声音处理",
              "AUDIO_TIMING_UNVERIFIED": "部分声音片段尚未核对音画同步，不能仅凭时间定位认定已对齐",
              "AUDIO_TIMING_ISSUE": "有声音片段被标记为音画不一致，相关时机判断需重新核查"}
    return gap.get("message") or labels.get(gap.get("code"), "部分声音处理尚未完成，技术详情保留在交接清单")


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write(path, content):
    with Path(path).open("w", encoding="utf-8", newline="\n") as f:
        f.write(content)
        f.flush()
        os.fsync(f.fileno())


def _validate_audio_timing(timing, segments, sources, revision, project_root):
    """Validate optional timing semantics and only hash currently checked clips.

    Disk-aware UI projections may conservatively downgrade a matching check to
    STALE. They may never promote an unchecked/stale binding to USER_CHECKED or
    change source coordinates. Historical checks whose binding no longer matches
    remain records, not authority to check a new listening derivative.
    """
    from .speech.timing import timing_for_segment

    if (not isinstance(timing, dict) or timing.get("schema_version") != "audio-timing-review.v1"
            or type(timing.get("revision")) is not int or timing["revision"] != revision
            or timing.get("verification_scope") != "THIS_SEGMENT"
            or timing.get("whole_recording_verified") is not False):
        raise ValueError("Invalid audio timing schema/revision/scope")
    checks, rows = timing.get("checks"), timing.get("segments")
    if not isinstance(checks, list) or not isinstance(rows, list):
        raise ValueError("Invalid audio timing checks/segments")
    check_ids = set()
    for check in checks:
        if (not isinstance(check, dict) or not isinstance(check.get("check_id"), str)
                or not check["check_id"] or check["check_id"] in check_ids
                or check.get("status") not in {"MATCHED", "MISMATCH"}
                or check.get("verification_scope") != "THIS_SEGMENT"
                or check.get("whole_source_sync_verified") is not False
                or check.get("requires_other_source_windows") is not True):
            raise ValueError("Invalid audio timing check identity/status/scope")
        if "revision" in check and (type(check["revision"]) is not int or not 1 <= check["revision"] <= revision):
            raise ValueError("Audio timing check revision is outside its frozen history")
        check_ids.add(check["check_id"])
    by_id = {s["segment_id"]: s for s in segments}
    if (len(by_id) != len(segments) or len(rows) != len(by_id)
            or any(not isinstance(row, dict) for row in rows)
            or {row.get("segment_id") for row in rows} != set(by_id)):
        raise ValueError("Audio timing segment coverage mismatch")
    hashed = {}
    for row in rows:
        if (row.get("verification_scope") != "THIS_SEGMENT"
                or row.get("whole_source_sync_verified") is not False
                or row.get("requires_other_source_windows") is not True):
            raise ValueError("Invalid audio timing segment scope")
        segment = by_id[row["segment_id"]]
        expected = timing_for_segment(segment, sources, checks)
        downgrade = row.get("status") == "STALE" and row.get("current_check") is None
        for key, value in expected.items():
            if downgrade and key in {"status", "reason", "current_check"}:
                continue
            if row.get(key) != value:
                raise ValueError(f"Audio timing segment binding/status mismatch: {row['segment_id']} / {key}")
        if expected.get("current_check") is not None:
            # Recompute independently of the stored projection. A forged STALE
            # display must not bypass checking the WAV underlying an active check.
            clip = Path(segment.get("clip_path", ""))
            if (not clip.is_absolute() or not within(clip, project_root / "work/vod-runs")
                    or clip.suffix.lower() != ".wav" or not clip.is_file()):
                raise ValueError(f"Checked audio clip unavailable: {row['segment_id']}")
            key = str(clip.resolve())
            if key not in hashed:
                hashed[key] = file_hash(clip)
            if hashed[key] != segment.get("clip_sha256"):
                raise ValueError(f"Checked audio clip checksum mismatch: {row['segment_id']}")


def _gaps(draft):
    gaps = list(draft["processing"].get("gaps", []))
    if draft["processing"]["status"] == "DRAFT":
        gaps.append({"stage": "audio", "code": "NOT_PROCESSED", "message": "音频尚未处理"})
    context = draft["context"]
    if context["map"]["id"] == "UNKNOWN":
        gaps.append({"stage": "context", "code": "UNKNOWN_MAP"})
    if not any(p.get("is_self") for p in context["participants"]):
        gaps.append({"stage": "context", "code": "UNKNOWN_SELF"})
    if any(p.get("agent_id") == "UNKNOWN" for p in context["participants"]):
        gaps.append({"stage": "context", "code": "PARTIAL_ROSTER"})
    assignments = draft.get("speaker_map", {}).get("assignments", [])
    unknown = sum(a.get("identity_state") in ("UNKNOWN", "CONFLICT", "CANDIDATE_NO_ANCHOR") for a in assignments)
    if unknown:
        gaps.append({"stage": "identity", "code": "UNRESOLVED_SPEAKERS", "segment_count": unknown})
    if any(a.get("identity_state") == "INFERRED_FROM_USER_ANCHOR" and not a.get("named_report_eligible", False)
           for a in assignments):
        gaps.append({"stage": "identity", "code": "PROPAGATION_POLICY_UNVALIDATED"})
    timing = draft.get("audio_timing", {}).get("segments", [])
    unresolved = sum(s.get("status") != "USER_CHECKED" for s in timing)
    issues = sum(s.get("status") == "ISSUE" for s in timing)
    if unresolved:
        gaps.append({"stage": "timing", "code": "AUDIO_TIMING_UNVERIFIED", "segment_count": unresolved})
    if issues:
        gaps.append({"stage": "timing", "code": "AUDIO_TIMING_ISSUE", "segment_count": issues})
    return gaps


def freeze_handoff(project_root: Path, run_dir: Path, draft: dict):
    """Caller holds the draft lock. Rename makes COMPLETE and all bytes visible together."""
    if not any(s["role"] == "pov" for s in draft["sources"]):
        raise PrepError("POV_REQUIRED", "最终提交前请选择第一视角录播。")
    if draft["processing"]["status"] == "PROCESSING":
        raise PrepError("PROCESSING_IN_PROGRESS", "本地处理尚未完成，请等待本次结果再提交。", 409)
    if any(not verify_source(s) for s in draft["sources"]):
        raise PrepError("SOURCE_CHANGED", "源录像不可访问或身份已变化，请重新定位并保存资料。", 409)
    if draft.get("speaker_map", {}).get("revision") != draft["revision"]:
        raise PrepError("MIXED_REVISIONS", "声音映射与当前资料版本不一致，请先刷新映射。", 409)
    submission_id = f"sub-{draft['draft_id']}-r{draft['revision']}"
    final = run_dir / "handoffs" / submission_id
    if final.exists():
        result = validate_handoff(final / "analysis-handoff.json", project_root)
        if result["status"] != "PASS":
            raise PrepError("INVALID_EXISTING_SUBMISSION", "已有提交校验失败，不能覆盖；请修复引用或创建新资料版本。", 409)
        return submission_response(final)
    from .speech.timing import timing_for_segment
    timing_snapshot = {"schema_version": "audio-timing-review.v1", "revision": draft["revision"],
        "verification_scope": "THIS_SEGMENT", "whole_recording_verified": False,
        "checks": draft.get("timing_checks", []),
        "segments": draft.get("audio_timing", {}).get("segments")}
    if timing_snapshot["segments"] is None:
        timing_snapshot["segments"] = [timing_for_segment(s, draft["sources"], timing_snapshot["checks"])
                                       for s in draft["segments"]]
    try:
        _validate_audio_timing(timing_snapshot, draft["segments"], draft["sources"],
                               draft["revision"], project_root)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise PrepError("HOLD_AUDIO_TIMING_EVIDENCE", f"声音时间核对证据无效，未创建新交接：{exc}", 409) from exc
    stage = run_dir / "handoffs" / (submission_id + ".staging")
    # A failed attempt is retained for diagnosis. A later retry uses a fresh directory.
    import uuid
    stage = stage.with_name(stage.name + "-" + uuid.uuid4().hex[:8])
    if not within(stage, project_root / "work/vod-runs"):
        raise PrepError("INVALID_OUTPUT", "交接目录不在本地运行范围。")
    stage.mkdir(parents=True)
    data = {"match-context": draft["context"], "sources": draft["sources"],
            "audio-manifest": draft.get("audio_manifest", {"status": "NOT_PROCESSED", "sources": []}),
            "speech-segments": draft["segments"], "speaker-annotations": draft["annotations"],
            "speaker-map": draft["speaker_map"],
            "audio-timing-review": timing_snapshot}
    prepared = {}
    for name, value in data.items():
        ext = ".jsonl" if name in ("speech-segments", "speaker-annotations") else ".json"
        path = stage / (name + ext)
        if ext == ".jsonl":
            _write(path, "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in value))
        else:
            atomic_json(path, value)
        prepared[name] = {"path": str(final / path.name), "sha256": file_hash(path), "revision": draft["revision"]}
    derivatives = []
    # Audio manifest paths and segment clip paths may reference immutable attempt files.
    def visit(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(child, str) and key.endswith("_path"):
                    p = Path(child)
                    if p.is_absolute() and within(p, project_root / "work/vod-runs"):
                        if not p.is_file():
                            raise PrepError("MISSING_DERIVATIVE", f"派生文件不可访问：{p.name}", 409)
                        derivatives.append({"path": str(p.resolve()), "fingerprint": fingerprint(p)})
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(data["audio-manifest"])
    visit(data["speech-segments"])
    unique_derivatives = {v["path"]: v for v in derivatives}
    gaps = _gaps({**draft, "audio_timing": timing_snapshot})
    manifest = {
        "schema_version": HANDOFF_SCHEMA, "design_version": DESIGN_VERSION,
        "submission_id": submission_id, "revision": draft["revision"], "created_at": now(),
        "project_root": str(project_root.resolve()),
        "skill_entry": str(project_root / ".agents/skills/valorant-vod-coach/SKILL.md"),
        "sources": draft["sources"], "prepared_artifacts": prepared,
        "derived_artifacts": list(unique_derivatives.values()),
        "preparation_status": "READY_FOR_AGENT_WITH_GAPS" if gaps else "READY_FOR_AGENT",
        "coverage_and_gaps": {"processing": draft["processing"], "gaps": gaps,
                              "sources": data["audio-manifest"].get("sources", []),
                              "speaker_counts": draft["speaker_map"].get("counts", {})},
        "pending_agent_work": PENDING,
        "user_context": draft["context"].get("focus", ""),
        "requested_output": draft["context"].get("requested_output", "AUTO"),
        "execution_mode": "MANUAL_AGENT_HANDOFF", "analysis_status": "NOT_STARTED",
        "prompt_template_version": "manual-agent-handoff.v1.3", "source_media_upload": False,
        "external_publication": False,
    }
    template = (project_root / "docs/design/templates/agent-analysis-handoff.prompt.md").read_text(encoding="utf-8")
    prompt = template.split("\n---", 1)[1].lstrip("\r\n")
    variables = {"PROJECT_ROOT": str(project_root), "SKILL_ENTRY": manifest["skill_entry"],
                 "HANDOFF_PATH": str(final / "analysis-handoff.json"), "SUBMISSION_ID": submission_id,
                 "HANDOFF_REVISION": str(draft["revision"]), "OUTPUT_DIR": str(run_dir / "analysis" / submission_id),
                 "START_COMMAND_JSON": json.dumps(["python", "-m", "valorant_analysis", "start", "--handoff",
                                                  str(final / "analysis-handoff.json"), "--harness", "generic"], ensure_ascii=False)}
    for name, value in variables.items():
        prompt = prompt.replace("{{" + name + "}}", value)
    if "{{" in prompt:
        raise PrepError("PROMPT_TEMPLATE_INVALID", "交接提示词仍含未填充字段。", 500)
    summary = (f"# 本地资料交接\n\n提交：{submission_id}\n\n版本：{draft['revision']}\n\n"
               f"状态：{'资料已就绪，含待核查项' if gaps else '资料已就绪'}\n\nAI 战术分析尚未开始。\n\n"
               f"已登记 {len(draft['sources'])} 份外置录像，{len(draft['segments'])} 个声音片段，"
               f"{len(draft['annotations'])} 条标注历史。\n\n"
               "实际缺口：\n\n" + ("\n".join("- " + gap_message(g) for g in gaps) or "- 无已登记准备缺口")
               + "\n\n后续由 Agent 完成：\n\n" + "\n".join("- " + p for p in PENDING) + "\n")
    _write(stage / "agent-prompt.md", prompt)
    _write(stage / "handoff-summary.md", summary)
    manifest["handoff_documents"] = {name: {"path": str(final / name), "sha256": file_hash(stage / name)}
                                      for name in ("agent-prompt.md", "handoff-summary.md")}
    atomic_json(stage / "analysis-handoff.json", manifest)
    atomic_json(stage / "COMPLETE.json", {"submission_id": submission_id,
                "manifest_sha256": file_hash(stage / "analysis-handoff.json")})
    if any(not verify_source(s) for s in draft["sources"]):
        raise PrepError("SOURCE_CHANGED", "提交期间源录像发生变化，本次交接未发布。", 409)
    stage.rename(final)
    return submission_response(final)


def submission_response(directory: Path):
    m = json.loads((directory / "analysis-handoff.json").read_text(encoding="utf-8"))
    return {k: m[k] for k in ("submission_id", "revision", "preparation_status", "analysis_status")} | {
        "project_root": m["project_root"], "handoff_path": str(directory / "analysis-handoff.json"), "directory": str(directory),
        "source_options": [{"source_id": s["source_id"], "role": s["role"], "duration_ms": s.get("duration_ms"),
                            "video_streams": [t["index"] for t in s["streams"] if t.get("codec_type") == "video"]}
                           for s in m["sources"]],
        "prompt": (directory / "agent-prompt.md").read_text(encoding="utf-8"),
        "summary": (directory / "handoff-summary.md").read_text(encoding="utf-8")}


def validate_handoff(path, project_root=None):
    result = {"status": "HOLD_INVALID_HANDOFF", "errors": [], "warnings": [], "manifest": {}, "snapshots": {}}
    try:
        path = Path(path).resolve(strict=True)
        m = json.loads(path.read_text(encoding="utf-8"))
        result["manifest"] = m
        root = Path(project_root or Path(__file__).resolve().parents[1]).resolve()
        if Path(m["project_root"]).resolve() != root or not within(path, root / "work/vod-runs"):
            raise ValueError("Handoff project/output path mismatch")
        if m.get("schema_version") != HANDOFF_SCHEMA or m.get("design_version") != DESIGN_VERSION:
            raise ValueError("Unsupported handoff schema/design")
        if path.name != "analysis-handoff.json" or m["submission_id"] != path.parent.name:
            raise ValueError("Submission ID/path mismatch")
        if not isinstance(m["revision"], int) or m["revision"] < 1:
            raise ValueError("Invalid revision")
        marker = json.loads((path.parent / "COMPLETE.json").read_text(encoding="utf-8"))
        if marker["submission_id"] != m["submission_id"] or marker["manifest_sha256"] != file_hash(path):
            raise ValueError("Incomplete or changed handoff manifest")
        if (m.get("execution_mode") != "MANUAL_AGENT_HANDOFF" or m.get("analysis_status") != "NOT_STARTED"
                or m.get("source_media_upload") is not False or m.get("external_publication") is not False):
            raise ValueError("Invalid manual/local handoff boundary")
        if m.get("preparation_status") not in ("READY_FOR_AGENT", "READY_FOR_AGENT_WITH_GAPS"):
            raise ValueError("Preparation is not ready")
        if not m.get("coverage_and_gaps") or not m.get("pending_agent_work"):
            raise ValueError("Missing preparation coverage or pending Agent scope")
        if Path(m["skill_entry"]).resolve() != root / ".agents/skills/valorant-vod-coach/SKILL.md" or not Path(m["skill_entry"]).is_file():
            raise ValueError("Skill entry unavailable or mismatched")
        sources = m["sources"]
        if len({s["source_id"] for s in sources}) != len(sources) or not any(s["role"] == "pov" for s in sources):
            raise ValueError("Missing/duplicate source")
        for s in sources:
            if within(Path(s["path"]), root) or not verify_source(s):
                result["errors"].append(f"Source unavailable or fingerprint changed: {s.get('source_id')}")
        for name in (*ARTIFACTS, *(n for n in OPTIONAL_ARTIFACTS if n in m["prepared_artifacts"])):
            artifact = m["prepared_artifacts"][name]
            p = Path(artifact["path"]).resolve(strict=True)
            if p.parent != path.parent or artifact["revision"] != m["revision"] or file_hash(p) != artifact["sha256"]:
                raise ValueError(f"Snapshot path/revision/checksum mismatch: {name}")
            text = p.read_text(encoding="utf-8")
            result["snapshots"][name] = [json.loads(row) for row in text.splitlines() if row.strip()] if p.suffix == ".jsonl" else json.loads(text)
        if result["snapshots"]["sources"] != sources:
            raise ValueError("Source snapshots disagree")
        if result["snapshots"]["speaker-map"].get("revision") != m["revision"]:
            raise ValueError("Speaker mapping revision mismatch")
        if "audio-timing-review" in result["snapshots"]:
            _validate_audio_timing(result["snapshots"]["audio-timing-review"],
                result["snapshots"]["speech-segments"], sources, m["revision"], root)
        for a in m.get("derived_artifacts", []):
            p = Path(a["path"])
            if not within(p, root / "work/vod-runs") or not p.is_file() or fingerprint(p) != a["fingerprint"]:
                result["errors"].append(f"Derived artifact unavailable or changed: {p.name}")
        for name in ("agent-prompt.md", "handoff-summary.md"):
            a = m["handoff_documents"][name]
            p = Path(a["path"]).resolve(strict=True)
            if p != path.parent / name or file_hash(p) != a["sha256"]:
                raise ValueError(f"Handoff document mismatch: {name}")
        if m["preparation_status"] == "READY_FOR_AGENT_WITH_GAPS":
            result["warnings"].append("Preparation contains declared gaps; Agent must retain scoped uncertainty.")
        if not result["errors"]:
            result["status"] = "PASS"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result["errors"].append(str(exc))
    return result
