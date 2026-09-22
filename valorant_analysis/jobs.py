"""Local web job ownership; persisted state never automatically re-sends requests."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import threading
import uuid

from valorant_prep.contracts import PrepError, atomic_json, now, safe_id, within
from .case_api import prepare_case, execute_case


class AnalysisJobs:
    def __init__(self, root, tools=None):
        self.root = Path(root).resolve()
        self.directory = self.root / "work/vod-runs/api-jobs"
        self.tools = tools or {}
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vod-case")
        self.lock = threading.RLock()
        self.active = {}
        self.closed = False

    def _path(self, job_id):
        return self.directory / (safe_id(job_id) + ".json")

    def _read(self, job_id):
        path = self._path(job_id)
        if not path.is_file():
            raise PrepError("JOB_NOT_FOUND", "案例任务不存在。", 404)
        return json.loads(path.read_text(encoding="utf-8"))

    def _write(self, record):
        record["updated_at"] = now()
        atomic_json(self._path(record["job_id"]), record)

    def _ensure_idle(self):
        if self.closed or any(not f.done() for f, _ in self.active.values()):
            raise PrepError("ANALYSIS_BUSY", "当前有一个案例正在处理，请等待完成或取消后再开始。", 409)

    def prepare(self, handoff, submission_id, params):
        with self.lock:
            self._ensure_idle()
            job_id = "case-" + uuid.uuid4().hex
            record = {"job_id": job_id, "submission_id": submission_id, "state": "PREPARING", "created_at": now()}
            self._write(record)
            event = threading.Event()
            self.active[job_id] = (self.pool.submit(self._prepare, job_id, handoff, params, event), event)
            return record

    def _prepare(self, job_id, handoff, params, event):
        try:
            result = prepare_case(self.root, handoff, tools=self.tools, **params)
            if event.is_set():
                # Extraction may finish; a cancelled preparation still cannot send anything.
                result["state"] = "AWAITING_CONSENT"
            with self.lock:
                record = self._read(job_id)
                record.update(result)
                self._write(record)
        except Exception as exc:
            self._failed(job_id, exc)

    def _failed(self, job_id, exc):
        with self.lock:
            record = self._read(job_id)
            record.update(state=exc.code if isinstance(exc, PrepError) else "HOLD_LOCAL_ANALYSIS",
                          error=exc.message if isinstance(exc, PrepError) else "处理未完成。资料保留在本地，未标记成功。")
            self._write(record)

    def get(self, job_id):
        with self.lock:
            record = self._read(job_id)
            if record["state"] in ("PREPARING", "QUEUED", "RUNNING", "RUNNING_DRAFT", "RUNNING_REVIEW"):
                owned = job_id in self.active and not self.active[job_id][0].done()
                run_path = record.get("run_path")
                if run_path and within(Path(run_path), self.root / "work/vod-runs"):
                    job_path = Path(run_path).parent / "api-job.json"
                    if job_path.is_file():
                        current = json.loads(job_path.read_text(encoding="utf-8"))
                        if owned or current.get("state") not in ("PREPARING", "RUNNING_DRAFT", "RUNNING_REVIEW"):
                            record.update(current)
                if not owned and record["state"] in ("PREPARING", "QUEUED", "RUNNING", "RUNNING_DRAFT", "RUNNING_REVIEW"):
                    record.update(state="HOLD_INTERRUPTED", error="上次执行已中断；请求结果可能未知，不会自动重新发送。")
                    self._write(record)
            # Local paths are useful to this local user, but never expose provider credentials.
            return record

    def list_for(self, submission_id):
        with self.lock:
            result = []
            for path in self.directory.glob("case-*.json"):
                value = json.loads(path.read_text(encoding="utf-8"))
                if value.get("submission_id") == submission_id:
                    result.append(self.get(value["job_id"]))
            return sorted(result, key=lambda v: v["created_at"], reverse=True)

    def execute(self, job_id, consent):
        with self.lock:
            self._ensure_idle()
            record = self.get(job_id)
            if record["state"] not in ("AWAITING_CONSENT", "PAUSED"):
                raise PrepError("JOB_NOT_READY", "当前任务不能启动或重复发送。", 409)
            if consent.get("approve_transfer") is not True or consent.get("plan_sha256") != record.get("plan_sha256"):
                raise PrepError("TRANSFER_CONSENT_REQUIRED", "请确认这个案例的实际发送范围。", 403)
            record["state"] = "QUEUED"
            self._write(record)
            event = threading.Event()
            self.active[job_id] = (self.pool.submit(self._execute, job_id, record["run_path"], consent, event), event)
            return record

    def _execute(self, job_id, run_path, consent, event):
        try:
            result = execute_case(self.root, run_path, cancel_event=event, **consent)
            with self.lock:
                record = self._read(job_id)
                record.update(result)
                self._write(record)
        except Exception as exc:
            self._failed(job_id, exc)

    def cancel(self, job_id):
        with self.lock:
            record = self.get(job_id)
            if job_id in self.active:
                self.active[job_id][1].set()
            record["cancel_requested"] = True
            record["cancel_note"] = "当前已发送请求可能仍会完成并计费；随后不会启动下一次模型调用。"
            self._write(record)
            return record

    def report(self, job_id):
        from .case_api import _sha
        record = self.get(job_id)
        path = Path(record.get("report_path", "__missing__"))
        if not path.is_file() or not within(path, self.root / "work/vod-runs") or path.suffix != ".html":
            raise PrepError("REPORT_UNAVAILABLE", "报告尚不可用。", 404)
        if _sha(path) != record.get("report_sha256"):
            raise PrepError("REPORT_CHANGED", "报告发生变化，请在本地核对。", 409)
        return path

    def close(self):
        with self.lock:
            self.closed = True
            for future, event in self.active.values():
                event.set()
        self.pool.shutdown(wait=False, cancel_futures=True)
