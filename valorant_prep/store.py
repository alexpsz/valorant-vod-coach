"""Single-writer draft storage and serial local speech jobs."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .contracts import PrepError, atomic_json, default_context, now, safe_id, validate_context, within
from .handoff import freeze_handoff
from .media import register_source, verify_source


class PrepStore:
    def __init__(self, project_root, config=None):
        self.root = Path(project_root).resolve()
        self.run_root = self.root / "work/vod-runs"
        self.run_root.mkdir(parents=True, exist_ok=True)
        self.config = dict(config or {})
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-speech")
        self.jobs = {}
        self.children = {}
        self.closing = False
        for path in self.run_root.glob("prep-*/draft.json"):
            try:
                draft = json.loads(path.read_text(encoding="utf-8"))
                if draft["processing"]["status"] == "PROCESSING":
                    previous = draft["processing"]
                    draft.setdefault("selected_streams", previous.get("selections", []))
                    draft["processing"] = {"status": "WITH_GAPS", "stage": "interrupted",
                        "interrupted_attempt_id": previous.get("attempt_id"),
                        "last_stage": previous.get("stage"),
                        "gaps": [{"code": "INTERRUPTED", "message": "本地服务已退出，上次声音处理未完成。草稿、标注和已生成的文件仍保留；继续准备会校验并复用已完成的提取与转写。"}]}
                    draft["revision"] += 1
                    self._map(draft)
                    atomic_json(path, draft)
            except (OSError, ValueError, KeyError):
                continue  # A corrupt draft is not shown as a successful session.

    def directory(self, draft_id):
        safe_id(draft_id)
        if not draft_id.startswith("prep-"):
            raise PrepError("INVALID_DRAFT", "资料标识无效。")
        result = self.run_root / draft_id
        if not within(result, self.run_root):
            raise PrepError("INVALID_DRAFT", "资料路径无效。")
        return result

    def _read(self, draft_id):
        try:
            d = json.loads((self.directory(draft_id) / "draft.json").read_text(encoding="utf-8"))
            label = d.get("context", {}).get("map", {}).get("label", "")
            stamp = datetime.fromisoformat(d["updated_at"]).astimezone().strftime("%m-%d %H:%M:%S")
            d.setdefault("title", f"{label if label and label != '不确定' else '未命名复盘'} · {stamp}")
            d.setdefault("selected_streams", d.get("processing", {}).get("selections", []))
            from .speech.identity import POLICY_VERSION
            if d.get("speaker_map", {}).get("policy", {}).get("version") != POLICY_VERSION:
                # Refresh the complete derived map before computing UI feedback.
                # Reading never rewrites annotations, the draft or frozen handoffs.
                self._map(d)
            else:
                self._review_views(d)
            return d
        except FileNotFoundError as exc:
            raise PrepError("DRAFT_NOT_FOUND", "本地资料不存在。", 404) from exc

    def _save(self, draft):
        draft["updated_at"] = now()
        atomic_json(self.directory(draft["draft_id"]) / "draft.json", draft)

    def _map(self, draft):
        from .speech import build_speaker_map, recommend_segments
        previous_digest = draft.get("speaker_map", {}).get("dependency_digest")
        draft["speaker_map"] = build_speaker_map(draft["segments"], draft["annotations"],
                     draft["context"]["participants"], draft["revision"], self.config)
        if previous_digest != draft["speaker_map"].get("dependency_digest"):
            draft.pop("last_annotation_impact", None)
        assignments = {row["segment_id"]: row for row in draft["speaker_map"].get("assignments", [])}
        for segment in draft["segments"]:
            segment.pop("text_corrected", None)
            segment.pop("text_correction_ref", None)
            row = assignments.get(segment["segment_id"], {})
            if "text_corrected" in row:
                segment["text_corrected"] = row["text_corrected"]
                segment["text_correction_ref"] = row.get("text_correction_annotation_id")
        draft["recommended_segment_ids"] = recommend_segments(draft["segments"], draft["speaker_map"])
        self._review_views(draft)

    def _review_views(self, draft):
        """Add current, read-only UI projections without migrating saved evidence."""
        from .speech.feedback import voice_feedback
        from .speech.timing import timing_for_segment
        draft["voice_feedback"] = voice_feedback(draft.get("segments", []), draft.get("annotations", []),
            draft.get("context", {}).get("participants", []), draft.get("speaker_map", {}))
        timings = []
        source_health, clip_health = {}, {}
        for segment in draft.get("segments", []):
            timing = timing_for_segment(segment, draft.get("sources", []), draft.get("timing_checks", []))
            if timing.get("current_check"):
                source_id = segment["source_id"]
                if source_id not in source_health:
                    source = next((s for s in draft.get("sources", []) if s["source_id"] == source_id), None)
                    source_health[source_id] = bool(source and verify_source(source))
                clip = Path(segment.get("clip_path", ""))
                key = (str(clip), segment.get("clip_sha256"))
                if key not in clip_health:
                    try:
                        clip_health[key] = (clip.suffix == ".wav" and within(clip, self.directory(draft["draft_id"]))
                            and clip.is_file() and hashlib.sha256(clip.read_bytes()).hexdigest() == key[1])
                    except OSError:
                        clip_health[key] = False
                if not source_health[source_id] or not clip_health[key]:
                    timing.update(status="STALE", reason="CHECKED_MEDIA_CHANGED_OR_UNAVAILABLE", current_check=None)
            timings.append(timing)
        draft["audio_timing"] = {"schema_version": "audio-timing-review.v1",
            "verification_scope": "THIS_SEGMENT", "whole_recording_verified": False,
            "segments": timings}

    def _editable(self, draft, revision):
        if type(revision) is not int or revision != draft["revision"]:
            raise PrepError("REVISION_CONFLICT", "资料已更新，请刷新后核对当前版本。", 409)
        if draft["processing"]["status"] == "PROCESSING":
            raise PrepError("PROCESSING_IN_PROGRESS", "本地处理期间请等待完成，避免提交混合版本。", 409)

    def list_drafts(self):
        values = []
        with self.lock:
            for path in self.run_root.glob("prep-*/draft.json"):
                try:
                    d = self._read(path.parent.name)
                    values.append({k: d[k] for k in ("draft_id", "title", "revision", "updated_at", "processing", "context")})
                except (OSError, ValueError, KeyError):
                    continue
        return sorted(values, key=lambda d: d["updated_at"], reverse=True)

    def create(self):
        with self.lock:
            d = {"schema_version": "valorant-prep-draft.v1", "draft_id": "prep-" + uuid.uuid4().hex[:16],
                 "title": f"未命名复盘 {len(self.list_drafts()) + 1}", "selected_streams": [],
                 "revision": 1, "context": validate_context(default_context()), "sources": [],
                 "processing": {"status": "DRAFT", "stage": "not_started", "gaps": []},
                 "segments": [], "annotations": [], "submissions": [], "updated_at": now()}
            self._map(d)
            self._save(d)
            return copy.deepcopy(d)

    def get(self, draft_id):
        with self.lock:
            return self._read(draft_id)

    def update(self, draft_id, body):
        with self.lock:
            d = self._read(draft_id)
            self._editable(d, body.get("expected_revision"))
            context = validate_context(body.get("context", d["context"]))
            title = body.get("title", d["title"])
            if not isinstance(title, str) or not title.strip() or len(title.strip()) > 80:
                raise PrepError("INVALID_TITLE", "请输入 1–80 个字的草稿名称。")
            if "sources" in body:
                requested = body["sources"]
                if not isinstance(requested, list) or len(requested) > 2:
                    raise PrepError("INVALID_SOURCES", "首版支持一份第一视角和一份可选回放。")
                roles, sources = set(), []
                for spec in requested:
                    if not isinstance(spec, dict) or spec.get("role") in roles:
                        raise PrepError("INVALID_SOURCES", "每种录像角色只能选择一份。")
                    roles.add(spec.get("role"))
                    existing = next((s for s in d["sources"] if s["role"] == spec.get("role")
                                     and str(Path(spec.get("path", "")).resolve()) == s["path"]), None)
                    sources.append(existing if existing and verify_source(existing)
                                   else register_source(self.root, spec.get("path"), spec.get("role")))
                if len({s["source_id"] for s in sources}) != len(sources):
                    raise PrepError("DUPLICATE_SOURCE", "第一视角与回放不能指向同一份文件。")
                if sources != d["sources"]:
                    d["sources"] = sources
                    d["segments"] = []
                    d.pop("audio_manifest", None)
                    d["processing"] = {"status": "DRAFT", "stage": "sources_changed", "gaps": []}
            selections = body.get("selected_streams", d["selected_streams"])
            if not isinstance(selections, list):
                raise PrepError("INVALID_STREAMS", "音轨选择无效。")
            valid = {(s["source_id"], t["index"]) for s in d["sources"] for t in s["streams"] if t.get("codec_type") == "audio"}
            selected = []
            for item in selections:
                if not isinstance(item, dict) or type(item.get("stream_index")) is not int:
                    raise PrepError("INVALID_STREAMS", "音轨选择无效。")
                if (item.get("source_id"), item["stream_index"]) not in valid:
                    if "sources" in body:
                        continue
                    raise PrepError("INVALID_STREAMS", "该音轨已不属于当前录像，请重新选择。")
                if item not in selected:
                    selected.append(item)
            d["selected_streams"] = selected
            d["title"] = title.strip()
            d["context"] = context
            d["revision"] += 1
            self._map(d)
            self._save(d)
            return copy.deepcopy(d)

    def prepare(self, draft_id, body):
        with self.lock:
            d = self._read(draft_id)
            self._editable(d, body.get("expected_revision"))
            if not any(s["role"] == "pov" for s in d["sources"]):
                raise PrepError("POV_REQUIRED", "请先保存第一视角录播。")
            if any(not verify_source(s) for s in d["sources"]):
                raise PrepError("SOURCE_CHANGED", "源录像发生变化，请重新保存素材。", 409)
            selections = body.get("selections", [])
            if not isinstance(selections, list):
                raise PrepError("INVALID_STREAMS", "音轨选择无效。")
            seen = set()
            for selection in selections:
                key = (selection.get("source_id"), selection.get("stream_index"))
                source = next((s for s in d["sources"] if s["source_id"] == key[0]), None)
                if (key in seen or not source or isinstance(key[1], bool)
                    or not any(t.get("index") == key[1] and t.get("codec_type") == "audio" for t in source["streams"])):
                    raise PrepError("INVALID_STREAMS", "请选择已探测到的具体音轨；不会默认选择第一轨。")
                seen.add(key)
            d["revision"] += 1
            if body.get("skip_audio"):
                d["processing"] = {"status": "WITH_GAPS", "stage": "skipped", "gaps": [
                    {"code": "USER_SKIPPED_AUDIO", "message": "玩家选择暂不处理音频。"}]}
                # Valid older prepared material is retained; skipping does not erase references.
                self._map(d)
                self._save(d)
                return copy.deepcopy(d)
            if not selections:
                raise PrepError("EXPLICIT_STREAM_REQUIRED", "请勾选要处理的音轨，或选择暂不处理音频。")
            d["selected_streams"] = copy.deepcopy(selections)
            attempt = "attempt-" + uuid.uuid4().hex[:16]
            d["processing"] = {"status": "PROCESSING", "stage": "queued", "attempt_id": attempt,
                               "selections": selections, "gaps": []}
            self._map(d)
            self._save(d)
            revision = d["revision"]
            try:
                self.jobs[draft_id] = self.executor.submit(self._run_audio, copy.deepcopy(d), selections, attempt, revision)
            except RuntimeError as exc:
                d["processing"] = {"status": "WITH_GAPS", "stage": "queue_failed", "gaps": [
                    {"code": "AUDIO_QUEUE_FAILED", "message": str(exc)}]}
                self._save(d)
            return copy.deepcopy(d)

    def _run_audio(self, d, selections, attempt, revision):
        draft_id = d["draft_id"]
        output = self.directory(draft_id) / "speech-attempts" / attempt
        config = dict(self.config, project_root=str(self.root))
        request = {"sources": d["sources"], "selections": selections, "output_dir": str(output), "config": config}
        def progress(*args, **kwargs):
            with self.lock:
                current = self._read(draft_id)
                if current["revision"] != revision or current["processing"]["status"] != "PROCESSING":
                    return
                value = args[0] if args else kwargs
                current["processing"]["stage"] = value if isinstance(value, str) else str(value.get("stage", "processing"))
                if isinstance(value, dict):
                    current["processing"]["progress"] = value
                self._save(current)
        try:
            output.mkdir(parents=True, exist_ok=False)
            atomic_json(output / "request.json", request)
            progress("processing")
            command = [config.get("python_executable") or sys.executable, "-X", "utf8", "-m", "valorant_prep.speech",
                       str(output / "request.json"), str(output / "result.json")]
            with (output / "worker.log").open("w", encoding="utf-8") as log:
                with self.lock:
                    current = self._read(draft_id)
                    if self.closing or current["revision"] != revision or current["processing"]["status"] != "PROCESSING":
                        return
                    process = subprocess.Popen(command, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", errors="replace", bufsize=1,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), start_new_session=os.name != "nt")
                    self.children[draft_id] = process
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    try:
                        event = json.loads(line)
                        if isinstance(event, dict) and isinstance(event.get("progress"), dict):
                            progress(event["progress"])
                    except ValueError:
                        pass
                code = process.wait()
                process.stdout.close()
            if code or not (output / "result.json").is_file():
                raise RuntimeError(f"Audio worker exited {code}; see local worker.log")
            result = json.loads((output / "result.json").read_text(encoding="utf-8"))
            if any(not verify_source(s) for s in d["sources"]):
                raise RuntimeError("Source fingerprint changed during preparation")
            with self.lock:
                current = self._read(draft_id)
                if current["revision"] != revision or current["processing"]["status"] != "PROCESSING":
                    return
                current["segments"] = result["segments"]
                current["audio_manifest"] = result["audio_manifest"]
                current["processing"] = {"status": result["status"], "stage": "complete", "attempt_id": attempt,
                    "selections": selections, "gaps": result.get("gaps", []), "result_path": str(output / "result.json")}
                current["revision"] += 1
                self._map(current)
                self._save(current)
        except Exception as exc:
            with self.lock:
                current = self._read(draft_id)
                if current["revision"] == revision and current["processing"]["status"] == "PROCESSING":
                    current["processing"] = {"status": "WITH_GAPS", "stage": "failed", "attempt_id": attempt,
                        "gaps": [{"code": "AUDIO_WORKER_FAILED", "message": str(exc)}]}
                    current["revision"] += 1
                    self._map(current)
                    self._save(current)
        finally:
            with self.lock:
                self.children.pop(draft_id, None)

    @staticmethod
    def _stop_child(process):
        if process.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            import signal
            os.killpg(process.pid, signal.SIGTERM)

    def pause(self, draft_id, body):
        with self.lock:
            d = self._read(draft_id)
            if type(body.get("expected_revision")) is not int or body["expected_revision"] != d["revision"]:
                raise PrepError("REVISION_CONFLICT", "资料已更新，请刷新后再暂停。", 409)
            if d["processing"]["status"] != "PROCESSING":
                return d
            job = self.jobs.get(draft_id)
            if job:
                job.cancel()
            child = self.children.get(draft_id)
            if child:
                self._stop_child(child)
            d["revision"] += 1
            d["processing"] = {"status": "WITH_GAPS", "stage": "paused", "selections": d["processing"].get("selections", []),
                "gaps": [{"code": "USER_PAUSED_AUDIO", "message": "声音处理已暂停；已有标注保留，重试会新建处理尝试。"}]}
            self._map(d)
            self._save(d)
            return copy.deepcopy(d)

    def annotate(self, draft_id, body):
        with self.lock:
            d = self._read(draft_id)
            self._editable(d, body.get("expected_revision"))
            from .speech import build_speaker_map
            before_map = build_speaker_map(d["segments"], d["annotations"], d["context"]["participants"],
                                           d["revision"], self.config)
            before_revision = d["revision"]
            actions = {"CONFIRM_SINGLE_SPEAKER", "REJECT_CANDIDATE", "MULTIPLE_SPEAKERS", "GAME_VOICE", "UNKNOWN", "REVOKE", "CORRECT_TEXT"}
            action = body.get("action")
            if action not in actions:
                raise PrepError("INVALID_ANNOTATION", "声音操作无效。")
            segment = next((s for s in d["segments"] if s["segment_id"] == body.get("segment_id")), None)
            from .speech import anchor_reference
            supersedes = body.get("supersedes")
            old = next((a for a in d["annotations"] if a["annotation_id"] == supersedes), None) if supersedes else None
            if segment is None and old and old.get("segment_id") == body.get("segment_id") and old.get("anchor_reference"):
                matches = [s for s in d["segments"] if anchor_reference(s) == old["anchor_reference"]]
                segment = matches[0] if len(matches) == 1 else None
            if not segment:
                raise PrepError("SEGMENT_NOT_FOUND", "声音片段不在当前处理版本中。", 409)
            source = next((s for s in d["sources"] if s["source_id"] == segment["source_id"]), None)
            if not source or not verify_source(source):
                raise PrepError("SOURCE_CHANGED", "声音源已变化，不能应用旧片段标注。", 409)
            participant = body.get("participant_id")
            if action in ("CONFIRM_SINGLE_SPEAKER", "REJECT_CANDIDATE"):
                if not any(p["participant_id"] == participant and p["team"] == "ally" for p in d["context"]["participants"]):
                    raise PrepError("INVALID_PARTICIPANT", "请在我方名单中选择说话人。")
            if supersedes:
                same_anchor = old and old.get("anchor_reference") == anchor_reference(segment)
                if not old or not same_anchor:
                    raise PrepError("INVALID_SUPERSEDES", "被替代标注必须属于同一源、音轨、时间窗和证据版本。")
            if action == "REVOKE" and not supersedes:
                raise PrepError("INVALID_REVOKE", "撤销时需要选择已有标注。")
            if body.get("replace_identity"):
                if action not in {"CONFIRM_SINGLE_SPEAKER", "GAME_VOICE", "MULTIPLE_SPEAKERS", "UNKNOWN"}:
                    raise PrepError("INVALID_IDENTITY_REPLACEMENT", "只有身份判断可以替代旧身份标注。")
                from .speech.identity import active_annotations
                identity_actions = {"CONFIRM_SINGLE_SPEAKER", "GAME_VOICE", "MULTIPLE_SPEAKERS", "UNKNOWN", "REJECT_CANDIDATE"}
                supersedes = [a["annotation_id"] for a in active_annotations(d["annotations"])
                              if a["action"] in identity_actions and a.get("anchor_reference") == anchor_reference(segment)]
            scope = body.get("scope", "THIS_MATCH_SIMILAR_SPEECH" if action == "CONFIRM_SINGLE_SPEAKER" else "THIS_SEGMENT")
            if scope not in ("THIS_MATCH_SIMILAR_SPEECH", "THIS_SEGMENT"):
                raise PrepError("INVALID_SCOPE", "声音确认范围无效。")
            sample_use = body.get("sample_use", "CLEAN_REFERENCE")
            if sample_use not in ("CLEAN_REFERENCE", "CHALLENGE_SAMPLE", "EVALUATION_ONLY", "NONE"):
                raise PrepError("INVALID_SAMPLE_USE", "声音参考用途无效。")
            if segment.get("overlap") and action == "CONFIRM_SINGLE_SPEAKER" and sample_use == "CLEAN_REFERENCE":
                raise PrepError("OVERLAP_NOT_CLEAN", "多人重叠片段不能用作干净参考，可标为复杂样本或多人说话。")
            annotation = {"annotation_id": "ann-" + uuid.uuid4().hex[:16], "created_at": now(),
                "segment_id": segment["segment_id"], "source_id": segment["source_id"],
                "source_window_ms": segment["source_window_ms"], "stream_index": segment["stream_index"],
                "action": action, "participant_id": participant, "sample_use": sample_use,
                "scope": scope, "supersedes": supersedes, "annotation_revision": d["revision"] + 1,
                "anchor_reference": {"source_id": source["source_id"], "stream_index": segment["stream_index"],
                    "source_window_ms": segment["source_window_ms"], "source_fingerprint": source["fingerprint"],
                    "evidence_version": segment.get("evidence_version")}}
            if action == "CORRECT_TEXT":
                text = body.get("text_corrected")
                if not isinstance(text, str) or len(text) > 10000:
                    raise PrepError("INVALID_TEXT", "修订文字无效。")
                annotation["text_corrected"] = text
                segment["text_corrected"] = text
                segment["text_correction_ref"] = annotation["annotation_id"]
            d["annotations"].append(annotation)
            d["revision"] += 1
            d["analysis_invalidation"] = {"reason": "ANNOTATION_CHANGED", "affected_segment_id": segment["segment_id"],
                "automatic_agent_dispatch": False}
            self._map(d)
            from .speech.feedback import annotation_impact
            impact = annotation_impact(before_map, d["speaker_map"], annotation["annotation_id"],
                                       before_revision, d["revision"])
            d["last_annotation_impact"] = impact
            d.setdefault("annotation_impacts", []).append(impact)
            self._save(d)
            return copy.deepcopy(d)

    def check_timing(self, draft_id, body):
        """Record a user's bounded A/V check; never rewrite clocks or identities."""
        with self.lock:
            d = self._read(draft_id)
            self._editable(d, body.get("expected_revision"))
            segment = next((s for s in d["segments"] if s["segment_id"] == body.get("segment_id")), None)
            if not segment:
                raise PrepError("SEGMENT_NOT_FOUND", "声音片段不在当前处理版本中。", 409)
            source = next((s for s in d["sources"] if s["source_id"] == segment["source_id"]), None)
            if not source or not verify_source(source):
                raise PrepError("SOURCE_CHANGED", "源录像发生变化，请重新核对资料。", 409)
            clip = Path(segment.get("clip_path", ""))
            if not clip.is_file() or not within(clip, self.directory(draft_id)) or clip.suffix != ".wav":
                raise PrepError("CLIP_UNAVAILABLE", "声音片段不可播放，不能记录音画核对结果。", 409)
            if hashlib.sha256(clip.read_bytes()).hexdigest() != segment.get("clip_sha256"):
                raise PrepError("CLIP_CHANGED", "试听片段已变化，不能复用原有时间证据。", 409)
            from .speech.timing import validate_timing_check
            check = validate_timing_check(body, segment, d["sources"])
            check["revision"] = d["revision"] + 1
            d.setdefault("timing_checks", []).append(check)
            d["revision"] += 1
            d["analysis_invalidation"] = {"reason": "AUDIO_TIMING_REVIEW_CHANGED",
                "affected_segment_id": segment["segment_id"], "automatic_agent_dispatch": False}
            self._map(d)
            self._save(d)
            return copy.deepcopy(d)

    def submit(self, draft_id, body):
        with self.lock:
            d = self._read(draft_id)
            self._editable(d, body.get("expected_revision"))
            result = freeze_handoff(self.root, self.directory(draft_id), d)
            if not any(s["submission_id"] == result["submission_id"] for s in d["submissions"]):
                d["submissions"].append(result)
                self._save(d)
            return result

    def close(self):
        self.closing = True
        with self.lock:
            for process in self.children.values():
                self._stop_child(process)
        self.executor.shutdown(wait=True, cancel_futures=True)
