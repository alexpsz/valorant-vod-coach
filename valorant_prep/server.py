"""Loopback preparation and explicitly started API case experiments."""
from __future__ import annotations

import hmac
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from .catalog import catalog
from .contracts import PrepError, safe_id, within
from .media import browse_files, verify_source
from .store import PrepStore


def runtime_capabilities(root, config=None):
    """Inspect dependencies without opening a server or recovering draft state."""
    from .speech import capabilities
    root = Path(root).resolve()
    config = config or {}
    if not config.get("python_executable"):
        return capabilities(root, config)
    command = [config["python_executable"], "-X", "utf8", "-c",
               "import json,sys;from pathlib import Path;from valorant_prep.speech import capabilities;"
               "c=json.loads(sys.stdin.read());print(json.dumps(capabilities(Path(c['project_root']),c)))"]
    try:
        proc = subprocess.run(command, input=json.dumps(config | {"project_root": str(root)}),
            cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode:
            raise ValueError(proc.stderr[-500:])
        return json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"status": "HOLD_AUDIO_RUNTIME", "error": str(exc)}


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, root, config=None):
        if address[0] not in ("127.0.0.1", "localhost"):
            raise ValueError("Preparation server must bind loopback")
        self.root = Path(root).resolve()
        self.store = PrepStore(self.root, config)
        self.token = secrets.token_urlsafe(32)
        self.cached_capabilities = None
        from valorant_analysis.jobs import AnalysisJobs
        self.analysis_jobs = AnalysisJobs(self.root, {k: (config or {}).get(k) for k in ("ffmpeg", "ffprobe")})
        super().__init__(address, Handler)

    def server_close(self):
        self.analysis_jobs.close()
        super().server_close()
        self.store.close()

    def capabilities(self):
        if self.cached_capabilities is None:
            self.cached_capabilities = runtime_capabilities(self.root, self.store.config)
        return self.cached_capabilities


class Handler(BaseHTTPRequestHandler):
    server_version = "ValorantLocalPrep/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        # Never log request bodies, transcripts, session tokens or original paths.
        pass

    def _boundary(self):
        host = self.headers.get("Host", "")
        allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if host not in allowed:
            raise PrepError("INVALID_HOST", "仅支持本机访问。", 403)
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + host:
            raise PrepError("INVALID_ORIGIN", "不接受外部网页请求。", 403)
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            raise PrepError("INVALID_ORIGIN", "请从本地准备器页面访问。", 403)
        if self.command not in ("GET", "HEAD"):
            supplied = self.headers.get("X-Prep-Token", "")
            if not hmac.compare_digest(supplied, self.server.token):
                raise PrepError("INVALID_TOKEN", "连接已过期，请刷新本地页面。", 403)

    def _headers(self, status, content_type, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()

    def _json(self, data, status=200):
        content = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(content))
        if self.command != "HEAD":
            self.wfile.write(content)

    def _body(self):
        if self.headers.get("Content-Type", "").split(";", 1)[0] != "application/json":
            raise PrepError("JSON_REQUIRED", "仅接受本地 JSON 资料，不接受视频上传。", 415)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > 1024 * 1024:
                raise ValueError()
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError()
            return body
        except (ValueError, UnicodeError) as exc:
            self.close_connection = True
            raise PrepError("INVALID_JSON", "资料格式无效或请求过大。") from exc

    def _file(self, path, content_type=None):
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        extra = {"Accept-Ranges": "bytes"}
        requested = self.headers.get("Range")
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()) or size == 0:
                self._headers(416, "text/plain", 0, {"Content-Range": f"bytes */{size}"})
                return
            a, b = match.groups()
            if a:
                start, end = int(a), min(int(b) if b else size - 1, size - 1)
            else:
                start = max(0, size - int(b))
            if start > end or start >= size:
                self._headers(416, "text/plain", 0, {"Content-Range": f"bytes */{size}"})
                return
            status = 206
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
        length = max(0, end - start + 1)
        self._headers(status, content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream", length, extra)
        if self.command == "HEAD":
            return
        with path.open("rb") as file:
            file.seek(start)
            remaining = length
            while remaining:
                block = file.read(min(1024 * 1024, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def _route(self):
        self._boundary()
        path = unquote(urlsplit(self.path).path)
        parts = path.strip("/").split("/")
        store = self.server.store
        if self.command in ("GET", "HEAD"):
            if path == "/api/session":
                return self._json({"token": self.server.token, "project_root": str(self.server.root)})
            if path == "/api/bootstrap":
                return self._json({"token": self.server.token, "project_root": str(self.server.root),
                    "catalog": catalog(), "capabilities": self.server.capabilities(), "drafts": store.list_drafts()})
            if len(parts) == 3 and parts[:2] == ["api", "drafts"]:
                return self._json(store.get(parts[2]))
            if path == "/api/analysis/profiles":
                from valorant_analysis.case_api import public_profiles
                return self._json({"profiles": public_profiles(self.server.root)})
            if len(parts) == 4 and parts[:3] == ["api", "analysis", "jobs"]:
                return self._json(self.server.analysis_jobs.get(parts[3]))
            if len(parts) == 5 and parts[:3] == ["api", "analysis", "jobs"] and parts[4] == "report":
                return self._file(self.server.analysis_jobs.report(parts[3]), "text/html; charset=utf-8")
            if len(parts) == 3 and parts[0] in ("media", "clips"):
                d = store.get(parts[1])
                if parts[0] == "media":
                    source = next((s for s in d["sources"] if s["source_id"] == parts[2]), None)
                    if not source or not verify_source(source):
                        raise PrepError("SOURCE_UNAVAILABLE", "原录像不可访问或身份发生变化。", 409)
                    return self._file(Path(source["path"]))
                segment = next((s for s in d["segments"] if s["segment_id"] == parts[2]), None)
                clip = Path(segment.get("clip_path", "")) if segment else Path("__missing__")
                if not clip.is_file() or not within(clip, store.directory(parts[1])) or clip.suffix != ".wav":
                    raise PrepError("CLIP_UNAVAILABLE", "该声音片段尚不可播放。", 404)
                return self._file(clip, "audio/wav")
            static = Path(__file__).parent / "web"
            file = static / ("index.html" if path == "/" else path.lstrip("/"))
            if not within(file, static) or not file.is_file() or file.suffix not in (".html", ".css", ".js", ".svg", ".woff2"):
                raise PrepError("NOT_FOUND", "页面不存在。", 404)
            return self._file(file)
        body = self._body()
        if self.command == "POST" and path == "/api/analysis/probe":
            from valorant_analysis.case_api import probe_profile
            if body.get("approve_probe") is not True:
                raise PrepError("PROBE_CONSENT_REQUIRED", "此操作发送两张合成测试图，可能产生一次调用费用；请确认。", 403)
            return self._json(probe_profile(self.server.root, body.get("profile_id"), allow_cloud=body.get("allow_cloud") is True))
        if self.command == "POST" and path == "/api/analysis/prepare":
            draft = store.get(body.get("draft_id"))
            submission = next((s for s in draft["submissions"] if s["submission_id"] == body.get("submission_id")), None)
            if not submission:
                raise PrepError("SUBMISSION_NOT_FOUND", "请选择已冻结的本次资料。", 404)
            params = {k: body.get(k) for k in ("profile_id", "start_ms", "end_ms", "video_stream_index")}
            params["sampling_fps"] = body.get("sampling_fps", 4)
            return self._json(self.server.analysis_jobs.prepare(submission["handoff_path"], submission["submission_id"], params), 202)
        if self.command == "POST" and path == "/api/analysis/list":
            draft = store.get(body.get("draft_id"))
            sid = body.get("submission_id")
            if not any(s["submission_id"] == sid for s in draft["submissions"]):
                raise PrepError("SUBMISSION_NOT_FOUND", "资料版本不存在。", 404)
            return self._json({"jobs": self.server.analysis_jobs.list_for(sid)})
        if self.command == "POST" and len(parts) == 5 and parts[:3] == ["api", "analysis", "jobs"]:
            if parts[4] == "cancel":
                return self._json(self.server.analysis_jobs.cancel(parts[3]))
            if parts[4] == "execute":
                consent = {"plan_sha256": body.get("plan_sha256"), "approve_transfer": body.get("approve_transfer") is True,
                           "allow_cloud": body.get("allow_cloud") is True}
                return self._json(self.server.analysis_jobs.execute(parts[3], consent), 202)
        if self.command == "POST" and path == "/api/browse-files":
            return self._json(browse_files(body.get("path")))
        if self.command == "POST" and path == "/api/pick-file":
            raise PrepError("PICKER_REPLACED", "文件选择器已更新，请刷新页面后在网页内选择录像。", 410)
        if self.command == "POST" and path == "/api/drafts":
            return self._json(store.create(), 201)
        if self.command == "POST" and path == "/api/open-folder":
            d = store.get(body.get("draft_id"))
            submission = next((s for s in d["submissions"] if s["submission_id"] == body.get("submission_id")), None)
            if not submission:
                raise PrepError("SUBMISSION_NOT_FOUND", "交接目录不存在。", 404)
            folder = Path(submission["directory"])
            if not folder.is_dir() or not within(folder, store.directory(d["draft_id"])):
                raise PrepError("SUBMISSION_NOT_FOUND", "交接目录不可访问。", 404)
            if os.name == "nt":
                os.startfile(str(folder))
            else:
                subprocess.Popen(["open" if __import__("sys").platform == "darwin" else "xdg-open", str(folder)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return self._json({"opened": True})
        if len(parts) in (3, 4) and parts[:2] == ["api", "drafts"]:
            draft_id = safe_id(parts[2])
            if self.command == "PUT" and len(parts) == 3:
                return self._json(store.update(draft_id, body))
            if self.command == "POST" and len(parts) == 4:
                actions = {"prepare": store.prepare, "pause": store.pause, "annotations": store.annotate,
                           "timing-checks": store.check_timing, "submit": store.submit}
                if parts[3] in actions:
                    return self._json(actions[parts[3]](draft_id, body))
        raise PrepError("NOT_FOUND", "接口不存在。", 404)

    def _respond(self):
        try:
            self._route()
        except PrepError as exc:
            if self.command not in ("GET", "HEAD"):
                self.close_connection = True
            self._json({"error": {"code": exc.code, "message": exc.message}}, exc.status)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            self._json({"error": {"code": "LOCAL_OPERATION_FAILED", "message": "本地操作未完成，资料未标记成功。"}}, 500)

    def _handle(self):
        # Closing the in-page browser aborts its outstanding directory request.
        # The connection may disappear while sending either success or error JSON.
        try:
            self._respond()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    do_GET = do_HEAD = do_POST = do_PUT = _handle
