"""Read-only media registration. No implicit stream selection or media copy."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .contracts import PrepError, MEDIA_SUFFIXES, digest, fingerprint, within


def executable(root: Path, name: str):
    suffix = ".exe" if os.name == "nt" else ""
    for path in (root / ".tools/ffmpeg/bin" / (name + suffix),
                 Path(os.environ.get("FFMPEG_HOME", "__missing__")) / "bin" / (name + suffix)):
        if path.is_file():
            return str(path.resolve())
    return shutil.which(name)


def register_source(project_root: Path, path_string: str, role: str):
    if role not in ("pov", "replay") or not isinstance(path_string, str):
        raise PrepError("INVALID_SOURCE", "请选择第一视角或同场回放文件。")
    path = Path(path_string)
    if not path.is_absolute():
        raise PrepError("ABSOLUTE_PATH_REQUIRED", "请选择文件，或填写原录像的完整绝对路径。")
    path = path.resolve()
    if within(path, project_root):
        raise PrepError("SOURCE_MUST_BE_EXTERNAL", "原录像应保留在项目目录之外，请选择原始外置素材。")
    if not path.is_file() or path.suffix.lower() not in MEDIA_SUFFIXES:
        raise PrepError("SOURCE_NOT_FOUND", "录像不可访问或格式不支持，请重新选择。")
    before = fingerprint(path)
    ffprobe = executable(project_root, "ffprobe")
    if not ffprobe:
        raise PrepError("HOLD_MEDIA_RUNTIME", "本地缺少 ffprobe，无法确认媒体流。请按运行说明配置。", 503)
    try:
        result = subprocess.run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        metadata = json.loads(result.stdout)
        if result.returncode:
            raise ValueError(result.stderr[:500])
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise PrepError("HOLD_MEDIA_PROBE", f"无法读取录像元数据：{exc}", 422) from exc
    if fingerprint(path) != before:
        raise PrepError("HOLD_SOURCE_MUTATED", "读取期间源录像发生变化，请等待录制完成。", 409)
    streams = metadata.get("streams", [])
    if not any(s.get("codec_type") == "video" for s in streams):
        raise PrepError("NO_VIDEO_STREAM", "所选文件没有视频流。")
    duration = metadata.get("format", {}).get("duration")
    return {"source_id": "src-" + digest({"path": str(path), **before})[:20], "role": role,
            "path": str(path), "fingerprint": before,
            "duration_ms": round(float(duration) * 1000) if duration else None,
            "streams": streams, "container": metadata.get("format", {}),
            "probe_tool": str(ffprobe), "metadata_only": True}


def verify_source(source):
    try:
        path = Path(source["path"])
        return path.is_absolute() and path.is_file() and fingerprint(path) == source["fingerprint"]
    except (OSError, ValueError, KeyError):
        return False


def _local_drive_roots():
    """List local drive letters without scanning shares or drive contents."""
    if os.name != "nt":
        return [{"name": "/", "path": "/"}]
    import ctypes
    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    roots = []
    for index in range(26):
        drive = chr(65 + index) + ":\\"
        if mask & (1 << index) and kernel.GetDriveTypeW(drive) in (2, 3, 6):
            roots.append({"name": drive, "path": drive})
    return roots


def _browser_directory(path):
    # Reject UNC/device paths before filesystem access; do not resolve links.
    if not isinstance(path, str) or "\x00" in path:
        raise PrepError("INVALID_DIRECTORY", "请输入有效的本地文件夹路径。")
    if path.startswith(("\\\\", "//")):
        raise PrepError("LOCAL_DIRECTORY_REQUIRED", "仅支持本机磁盘，不支持网络共享路径。")
    directory = Path(path)
    if not directory.is_absolute():
        raise PrepError("ABSOLUTE_PATH_REQUIRED", "请输入文件夹的完整绝对路径。")
    directory = Path(os.path.normpath(path))
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(directory.anchor) not in (2, 3, 6):
            raise PrepError("LOCAL_DIRECTORY_REQUIRED", "请选择本机磁盘，不支持网络映射盘。")
    try:
        for component in reversed((directory, *directory.parents)):
            metadata = component.lstat()
            if component.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400:
                raise PrepError("DIRECTORY_LINK_UNSUPPORTED", "请选择实际文件夹，暂不浏览链接或联接目录。")
        if not directory.is_dir():
            raise PrepError("NOT_A_DIRECTORY", "所选路径不是文件夹。")
    except FileNotFoundError as exc:
        raise PrepError("DIRECTORY_NOT_FOUND", "文件夹不存在，请检查路径。", 404) from exc
    except PermissionError as exc:
        raise PrepError("DIRECTORY_ACCESS_DENIED", "没有权限读取此文件夹。", 403) from exc
    except OSError as exc:
        raise PrepError("DIRECTORY_UNAVAILABLE", "无法读取此本地文件夹。", 422) from exc
    return directory


def browse_files(path=None):
    """Read one local directory's metadata, never media contents.

    Return at most 1,000 visible directories/videos, sorted directories first.
    Stop after 10,000 scanned names as well. Omit links and Windows reparse
    points to avoid remote traversal and navigation loops. Truncated results
    can be narrowed by entering a more specific directory.
    """
    if path is None or (isinstance(path, str) and not path.strip()):
        home = _browser_directory(str(Path.home()))
        try:
            path = str(_browser_directory(str(home / "Videos")))
        except PrepError:
            path = str(home)
    directory = _browser_directory(path)
    entries = []
    truncated = False
    try:
        with os.scandir(directory) as listing:
            for scanned, item in enumerate(listing):
                if scanned >= 10000:
                    truncated = True
                    break
                if item.name.startswith(".") or item.name.casefold() in {"desktop.ini", "thumbs.db"}:
                    continue
                try:
                    metadata = item.stat(follow_symlinks=False)
                    if item.is_symlink() or getattr(metadata, "st_file_attributes", 0) & (0x2 | 0x4 | 0x400):
                        continue
                    if item.is_dir(follow_symlinks=False):
                        entry = {"name": item.name, "path": str(directory / item.name), "kind": "directory"}
                    elif item.is_file(follow_symlinks=False) and Path(item.name).suffix.lower() in MEDIA_SUFFIXES:
                        entry = {"name": item.name, "path": str(directory / item.name), "kind": "video", "size_bytes": metadata.st_size}
                    else:
                        continue
                except OSError:
                    continue  # A disappearing child does not hide its siblings.
                if len(entries) >= 1000:
                    truncated = True
                    break
                entries.append(entry)
    except PermissionError as exc:
        raise PrepError("DIRECTORY_ACCESS_DENIED", "没有权限读取此文件夹。", 403) from exc
    except FileNotFoundError as exc:
        raise PrepError("DIRECTORY_NOT_FOUND", "文件夹不存在，请检查路径。", 404) from exc
    except OSError as exc:
        raise PrepError("DIRECTORY_UNAVAILABLE", "无法读取此本地文件夹。", 422) from exc
    entries.sort(key=lambda entry: (entry["kind"] != "directory", entry["name"].casefold(), entry["name"]))
    return {"path": str(directory), "parent": str(directory.parent) if directory.parent != directory else None,
            "roots": _local_drive_roots(), "entries": entries, "truncated": truncated}
