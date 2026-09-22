"""Deterministic, scoped case rendering; no perception or coaching acceptance.

``render_case_report`` is a pure presentation function for a validated revision
record. It cannot authenticate media or the caller's validation declaration.
``write_case_report`` is the runtime entry point: it revalidates the registered
revision and dependencies while holding the run writer lock, then writes a new
immutable report revision. Neither entry point publishes or accepts a report.
"""
from __future__ import annotations

import hashlib
import html
from pathlib import Path
import re

from .contracts import (canonical_sha256, identifier, integer,
                        require, sha256, work_path, write_json)
from .decision_contracts import rows, references

REPORT_SCHEMA = "valorant-decision-report.v1"
RENDERER_VERSION = "decision-markdown.v1"
_DIMENSIONS = {"DECISION": "决策比较", "EXECUTION": "执行过程",
               "OUTCOME": "结果", "TRAINING": "训练行动"}
_PREMISES = {
    "information_available": "信息是否已进入玩家渠道",
    "original_task": "原任务", "original_task_releasable": "原任务能否释放或交接",
    "route_safe": "路线风险", "resources_available": "可用资源",
    "opportunity_window": "该动作的机会窗口", "arrival_time": "到达或生效时间",
    "information_ms": "信息到达区间", "preparation_ms": "准备时间区间",
    "travel_or_effect_ms": "到达或生效耗时区间", "opportunity_end_ms": "机会结束区间",
    "threat_or_objective": "威胁或目标约束", "actual_effect": "实际作用",
    "task_or_objective": "任务或目标",
}
_BLOCKERS = {
    "UNVERIFIED_OBSERVATION": "支持观察尚未核实",
    "UNKNOWN_OR_CONFLICTED_PREMISE": "所需前提未知或冲突",
    "MISSING_CRITICAL_PREMISE": "缺少关键前提",
    "INFORMATION_UNAVAILABLE": "当时的信息可得性未建立",
    "INFORMATION_AND_OPTION_COMPARISON_REQUIRED": "缺少信息与选项比较",
    "POSSIBLE_ROLE_IS_NOT_ESTABLISHED_CONTRIBUTION": "可能的职责尚不能证明实际贡献",
    "AUDIO_EVIDENCE_UNIMPLEMENTED": "当前图像证据不能核实音频判断",
    "CONTINUOUS_ABSENCE_COVERAGE_UNVERIFIED": "采样点不足以证明连续区间内没有事件",
    "SUPPORTED_SUPPORT_ARRIVAL_REQUIRED": "缺少证据支持的支援到达区间",
}
_EXPOSURE = {
    "AUDIT_ONLY_EXPOSURE_UNKNOWN": "此前材料暴露未知；本记录属于审计式复盘，未证明盲评。",
    "DECLARED_PREDECISION_CONTEXT": "记录声明只使用决策前材料；该声明不证明宿主已隔离其他文件或历史上下文。",
    "PRIOR_EXPOSURE_RECONSTRUCTION": "此前已接触后续或其他视角材料；这是重建评价，不能视为盲评。",
}
_LOCAL_PATH = re.compile(
    r"(?i)(?:(?<![a-z0-9])[a-z]:[\\/]|\\\\|file\s*:|(?<![a-z0-9/:])/[^\s<>\"']+)"
)


def _text(value):
    """Display prose as text, never active Markdown/HTML or a local file link.

    Only explicitly selected public-facing fields reach this function. Arbitrary
    private prose cannot be identified by a regex; content/privacy review remains
    required. Path-shaped strings are rejected, never silently stripped.
    """
    require(isinstance(value, str) and bool(value.strip()), "HOLD_REPORT_MAPPING", "Report text is required")
    require(not _LOCAL_PATH.search(value), "HOLD_REPORT_PRIVACY", "Public-facing report field contains a local path")
    require(not any(ord(c) < 32 and c not in "\n\r\t" for c in value),
            "HOLD_REPORT_PRIVACY", "Report text contains control characters")
    text = html.escape(value.replace("\r\n", "\n").replace("\r", "\n"), quote=True)
    text = re.sub(r"([\\`*_{}\[\]()#+.!|>~-])", r"\\\1", text)
    return text.replace("\n", "<br>").replace("\t", " ")


def _clock(ms):
    require(integer(ms) and ms >= 0, "HOLD_INVALID_TIME", "Report clock must use integer milliseconds")
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def _span(value):
    require(isinstance(value, list) and len(value) == 2 and value[0] < value[1],
            "HOLD_INVALID_TIME", "Report window must be nonempty")
    return f"[{_clock(value[0])}, {_clock(value[1])})"


def _index(case):
    return {name: rows(case.get(name), key) for name, key in (
        ("identities", "identity_id"),
        ("observations", "observation_id"), ("information", "information_id"),
        ("premises", "premise_id"), ("options", "option_id"),
        ("relations", "relation_id"), ("judgments", "judgment_id"),
        ("report_mapping", "statement_id"))}


def _dependencies(judgment, index):
    """All displayed premise/evidence refs include option and timing dependencies."""
    premises = set(judgment.get("premise_ids", []))
    options = references(judgment.get("option_ids", []), index["options"], "report options")
    for option in options:
        premises.update(option.get("premise_ids", []))
        premises.update((option.get("timing") or {}).get("premise_ids", []))
    references(sorted(premises), index["premises"], "report premises")
    pending = list(premises)
    while pending:
        pid = pending.pop()
        parents = index['premises'][pid].get('premise_ids', [])
        references(parents, index['premises'], 'report transitive premises')
        for parent in parents:
            if parent not in premises:
                premises.add(parent)
                pending.append(parent)
    observations = set(judgment.get("observation_ids", [])) | set(judgment.get("contrary_observation_ids", []))
    for pid in premises:
        observations.update(index["premises"][pid]["observation_ids"])
    for info in references(judgment.get("information_ids", []), index["information"], "report information"):
        observations.add(info["observation_id"])
    for relation in references(judgment.get("relation_ids", []), index["relations"], "report relations"):
        for anchor in relation["anchors"]:
            observations.update((anchor["left_observation_id"], anchor["right_observation_id"]))
        for link in relation.get("observation_links", []):
            observations.update((link["left_observation_id"], link["right_observation_id"]))
    references(sorted(observations), index["observations"], "report observations", allow_empty=False)
    return sorted(premises), sorted(observations)


def render_case_report(case_record):
    """Return stable Chinese Markdown for an already validated revision record.

    Pure rendering checks the input hash and exact judgment-to-prose mapping. It
    does not open files, infer viewing, or authenticate a caller-created record.
    Use ``write_case_report`` when exporting a real registered run.
    """
    require(isinstance(case_record, dict) and case_record.get("schema_version") == "valorant-decision-revision.v1",
            "HOLD_INVALID_CASE", "Expected a validated decision revision record")
    case = case_record.get("case")
    require(isinstance(case, dict) and case_record.get("input_fingerprint") == canonical_sha256(case),
            "HOLD_DECISION_CHANGED", "Case input no longer matches its revision fingerprint")
    require(case_record.get("external_publication") is False, "HOLD_REPORT_PRIVACY", "Case report export has no publication authority")
    validation = case_record.get("validation", {})
    require(validation.get("semantic_validation") == "REQUIRES_CONTENT_REVIEW"
            and validation.get("coaching_acceptance") == "NOT_ASSESSED",
            "HOLD_CONTENT_REVIEW_REQUIRED", "Mechanical validation cannot declare coaching acceptance")
    index = _index(case)
    eligibility = validation.get("judgments", {})
    require(set(eligibility) == set(index["judgments"]), "HOLD_DECISION_CHANGED", "Validation does not cover this judgment revision")
    require(validation.get("report_statement_count") == len(index["report_mapping"]),
            "HOLD_REPORT_MAPPING", "Report mapping count changed")
    mapped = []
    for sid, entry in sorted(index["report_mapping"].items()):
        judgments = references(entry.get("judgment_ids"), index["judgments"], "mapped judgments", allow_empty=False)
        require(entry.get("text") == "\n".join(j["statement"] for j in judgments),
                "HOLD_REPORT_MAPPING", "Report text must preserve the exact judgment statements")
        for j in judgments:
            check = eligibility[j["judgment_id"]]
            require(check.get("status") == "SUPPORTED_WITHIN_SCOPE" and check.get("blocked_by") == []
                    and j["status"] != "UNVERIFIED", "HOLD_JUDGMENT_BLOCKED", "A mapped judgment is blocked")
            require(j["dimension"] in _DIMENSIONS, "HOLD_REPORT_MAPPING", "Unknown report dimension")
            if j.get("conditional_premise_ids"):
                require(j.get("strength") == "CONDITIONAL" and bool(j.get("conditions"))
                        and j["conditions"] in j["statement"],
                        "HOLD_REPORT_MAPPING", "Conditional qualifications were removed")
            mapped.append((sid, j))

    cid = identifier(case.get("case_id"), "case_id")
    lines = [f"# 决策案例：{_text(cid)}", ""]
    if case.get("scenario_kind") == "SYNTHETIC":
        lines += ["**SYNTHETIC：纯合成机械示例，没有真实比赛、图像或观看事实；不作为教练质量样板。**", ""]
    lines += [f"回合 {_text(case['round_id'])} · 主体 {_text(case['subject_id'])} · "
              f"{_text(case['source_id'])} {_clock(case['decision_ms'])} · 案例修订 {case['revision']}", "",
              "本页只覆盖这个决策案例，不能替代完整整场报告，也不能由单个事件判断重复习惯。"
              "程序检查覆盖引用、依赖和输出映射；事实准确性、战术解释与教学效果仍需内容审查。", ""]

    situation = [(sid, j) for sid, j in mapped
                 if j['kind'] == 'LOCAL_OBSERVATION' and j['dimension'] == 'DECISION']
    lines += ["## 局面", ""]
    if situation:
        for sid, j in situation:
            lines += [f"{_text(j['statement'])} （{_text(sid)}）", "",
                      f"适用范围：{_text(j['scope'])}", ""]
            if j.get('alternative'):
                lines += [f"另一种解释：{_text(j['alternative'])}", ""]
    else:
        lines += ["当前修订没有可发布的局面陈述；以下内容仅按已登记判断的范围阅读。", ""]

    lines += ["## 玩家当时的信息边界", "", _EXPOSURE[case['exposure']['mode']], "",
              f"信息截止：{_text(case['source_id'])} {_clock(case['decision_ms'])}。"
              "渠道内可得不等于玩家已注意、理解或形成特定意图。", ""]
    used_info = sorted({i for _, j in mapped for i in j.get('information_ids', [])})
    if not used_info:
        lines += ["没有被发布判断引用的可得信息记录。", ""]
    for iid in used_info:
        info = index['information'][iid]
        obs = index['observations'][info['observation_id']]
        available = info['status'] == 'AVAILABLE'
        if available:
            require(obs['source_id'] == case['source_id'] and obs['window_ms'][1] <= case['decision_ms'] + 1
                    and info['available_ms'][1] <= case['decision_ms'] and obs['status'] != 'UNVERIFIED',
                    'HOLD_INFORMATION_LEAK', 'Future or replay information cannot appear as player-available')
            identity = index['identities'][obs['identity_id']]
            qualifications = []
            if obs['status'] == 'INFERRED':
                qualifications.append('线索内容是推断，尚非直接确认事实')
            if identity['status'] != 'CONFIRMED':
                qualifications.append('主体身份仍为推定或未知')
            qualification = '（' + '；'.join(qualifications) + '）' if qualifications else ''
            lines += [f"- {_text(iid)}：{_text(obs['statement'])}{qualification}",
                      f"  可得区间 {_clock(info['available_ms'][0])}–{_clock(info['available_ms'][1])}，"
                      f"观察 {_text(obs['observation_id'])}。"]
        else:
            lines += [f"- {_text(iid)}：信息可得性未知，不能据此认定玩家当时知道。"]
    lines.append("")

    for dimension, heading in _DIMENSIONS.items():
        selected = [(sid, j) for sid, j in mapped if j['dimension'] == dimension
                    and not (j['kind'] == 'LOCAL_OBSERVATION' and dimension == 'DECISION')]
        lines += [f"## {heading}", ""]
        if not selected:
            lines += ["本修订未提供这一维度可发布的判断。", ""]
        for sid, j in selected:
            lines += [f"{_text(j['statement'])} （{_text(sid)}）", "",
                      f"适用范围：{_text(j['scope'])}", ""]
            if j.get('alternative'):
                lines += [f"另一种解释：{_text(j['alternative'])}", ""]
            pids, _ = _dependencies(j, index)
            unknown = [p for p in pids if index['premises'][p]['status'] != 'KNOWN']
            if unknown:
                labels = '、'.join(_text(_PREMISES.get(index['premises'][p]['name'], index['premises'][p]['name'])) for p in unknown)
                lines += [f"影响本判断的未决前提：{labels}。这里保留条件推论，不认定条件已成立。", ""]

    lines += ["## 条件替代", ""]
    used_options = sorted({oid for _, j in mapped for oid in j.get('option_ids', [])})
    if not used_options:
        lines += ["没有被发布判断引用的替代动作；当前案例不支持补写建议。", ""]
    for oid in used_options:
        option = index['options'][oid]
        lines += [f"- 候选 {_text(oid)}：{_text(option['action'])}",
                  f"  适用条件：{_text(option['conditions'])}"]
        timing = option.get('timing')
        if timing:
            slack = timing['slack_ms']
            lines += [f"  时间余量区间：{slack[0]}–{slack[1]} ms（{_text(timing['source_id'])} 时钟）；"
                      f"机会定义：{_text(timing['opportunity_definition'])}。"
                      "时间允许仍需路线、资源与原任务条件成立；赶不上该窗口也不评价更早决策。"]
    lines.append("")

    lines += ["## 尚未解决的问题", ""]
    any_gap = False
    for pid, premise in sorted(index['premises'].items()):
        if premise['status'] != 'KNOWN':
            affected = [jid for jid, j in sorted(index['judgments'].items()) if pid in _dependencies(j, index)[0]]
            if affected:
                any_gap = True
                lines += [f"- {_text(_PREMISES.get(premise['name'], premise['name']))}（{_text(pid)}）"
                          f"尚未确定；影响判断 {', '.join(_text(x) for x in affected)}，不阻断无关发现。"]
    for jid, checked in sorted(eligibility.items()):
        if checked['status'] == 'BLOCKED':
            any_gap = True
            reasons = '；'.join(_text(_BLOCKERS.get(reason, reason)) for reason in checked['blocked_by'])
            lines += [f"- 判断 {_text(jid)} 暂不发布：{reasons}。"]
    if not any_gap:
        lines += ["本修订没有登记影响已有判断的未决项；这不证明整场覆盖或内容质量已获接受。"]
    lines += ["", "## 证据与修订附录", "",
              "窗口采用各来源自身的毫秒时钟，左闭右开；不同来源的时间不能直接相减。"
              "此处只记录引用，不表示渲染器已打开、看懂或核实图像。", "",
              "| 陈述 | 判断 / 内部状态 | 支持及依赖观察 |", "|---|---|---|"]
    all_observations = set()
    for sid, j in mapped:
        _, oids = _dependencies(j, index)
        all_observations.update(oids)
        lines.append(f"| {_text(sid)} | {_text(j['judgment_id'])} / {_text(j['status'])} | {', '.join(_text(x) for x in oids)} |")
    lines += ["", "| 观察 / 状态 | 来源 / 时间窗口 | 主体 / 身份引用 / 身份状态 | 证据 packet / evidence ID |", "|---|---|---|---|"]
    for oid in sorted(all_observations):
        obs = index['observations'][oid]
        evidence = '; '.join(f"{_text(r['packet_id'])} / {_text(r['evidence_id'])}" for r in obs['evidence_refs'])
        identity = index['identities'][obs['identity_id']]
        lines.append(f"| {_text(oid)} / {_text(obs['status'])} | {_text(obs['source_id'])} {_span(obs['window_ms'])} | "
                     f"{_text(obs['subject_id'])} / {_text(obs['identity_id'])} / {_text(identity['status'])} | {evidence} |")
    lines += ["", f"案例内容 SHA256：`{case_record['input_fingerprint']}`", "",
              f"渲染合同：`{RENDERER_VERSION}`。内容审查：`REQUIRES_CONTENT_REVIEW`；"
              "教练质量：`NOT_ASSESSED`；外部发布：`false`。", ""]
    return '\n'.join(lines)


def write_case_report(run_path, case_id, project_root=None):
    """Revalidate a run and write a new immutable, hash-bound Markdown revision.

    The manifest binds the exact case receipt, case content and renderer bytes.
    Content review must cite this manifest/report hash; a later case or renderer
    revision requires a new export/review. Partial failed directories are retained
    for diagnosis and never overwritten or promoted to completed reports.
    """
    from . import decision_runtime as cases
    from . import runtime

    root = Path(project_root or runtime.DEFAULT_ROOT).resolve()
    identifier(case_id, 'case_id')
    with runtime._locked(run_path, root) as state:
        cases._check(run_path, root)
        cases.validate_state(state, root)
        _, receipt = cases._latest_case(state, case_id)
        record = cases._read_receipt(state, receipt)
        markdown = render_case_report(record)
        contract_path = Path(__file__).resolve().parents[1] / 'docs/design/decision-case-contract.md'
        require(contract_path.is_file(), 'HOLD_REPORT_CONTRACT_UNAVAILABLE', 'Report contract is missing from this installation')
        contract_hash = sha256(contract_path)
        parent = work_path(Path(state['run_path']).parent / 'decision-runtime/reports' / case_id,
                           root, exists=False)
        parent.mkdir(parents=True, exist_ok=True)
        revision = 1
        while True:
            folder = work_path(parent / f'report-r{revision:04d}', root, exists=False)
            try:
                folder.mkdir()
                break
            except FileExistsError:
                revision += 1
        path = folder / 'report.md'
        with path.open('xb') as file:
            file.write(markdown.encode('utf-8'))
        manifest = {
            'schema_version': REPORT_SCHEMA, 'case_id': case_id,
            'case_revision': record['case']['revision'], 'report_revision': revision,
            'case_sha256': receipt['sha256'], 'input_fingerprint': record['input_fingerprint'],
            'renderer_version': RENDERER_VERSION, 'renderer_sha256': sha256(Path(__file__)),
            'report_contract_sha256': contract_hash,
            'report_file': 'report.md', 'sha256': hashlib.sha256(markdown.encode('utf-8')).hexdigest(),
            'content_review': 'REQUIRES_CONTENT_REVIEW', 'coaching_acceptance': 'NOT_ASSESSED',
            'scope': 'PARTIAL_CASE_ONLY', 'external_publication': False,
        }
        manifest_path = folder / 'manifest.json'
        write_json(manifest_path, manifest, exclusive=True)
        return {**manifest, 'status': 'REPORT_WRITTEN', 'path': str(path),
                'manifest_path': str(manifest_path), 'manifest_sha256': sha256(manifest_path)}
