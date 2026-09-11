"""Thread-safe yt-dlp job queue. Only the Python standard library is required."""

from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlsplit
import uuid


PROGRESS_MARKER = "__LVD_PROGRESS__:"
POSTPROCESS_MARKER = "__LVD_POSTPROCESS__:"
INFO_MARKER = "__LVD_INFO__:"
FILE_MARKER = "__LVD_FILE__:"
ACTIVE_STATUSES = frozenset({"downloading", "processing"})
FINISHED_STATUSES = frozenset({"completed", "failed", "canceled", "interrupted"})
ALL_STATUSES = ACTIVE_STATUSES | FINISHED_STATUSES | {"queued"}
JOB_OPTION_KEYS = frozenset({"format", "quality", "playlist", "skip_existing"})
PUBLIC_JOB_KEYS = (
    "id", "url", "title", "status", "progress", "speed", "eta", "error",
    "output_path", "created_at", "format", "quality", "playlist", "skip_existing",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _has_control(value: str) -> bool:
    return any(unicodedata.category(char) == "Cc" for char in value)


def _validate_url(value: Any) -> str:
    if not isinstance(value, str) or _has_control(value):
        raise ValueError("網址必須是文字，且不能包含控制字元。")
    value = value.strip()
    if not value or len(value) > 8192 or any(char.isspace() for char in value):
        raise ValueError("請輸入有效的 HTTP 或 HTTPS 網址。")
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "\\" in parsed.netloc
            or (port is not None and not 1 <= port <= 65535)
        ):
            raise ValueError
    except ValueError:
        raise ValueError("網址必須使用 HTTP 或 HTTPS，且不能包含帳號密碼。") from None
    return value


def _validate_settings(values: Any, current: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(values, dict):
        raise ValueError("設定必須是物件。")
    unknown = set(values) - set(current)
    if unknown:
        raise ValueError("包含不支援的設定欄位。")
    result = dict(current)
    result.update(values)
    for key, allowed in (("format", {"video", "mp3", "m4a"}), ("quality", {"best", "1080", "720"})):
        if not isinstance(result[key], str) or result[key] not in allowed:
            raise ValueError("不支援的音訊格式或畫質。")
    for key in ("playlist", "skip_existing"):
        if type(result[key]) is not bool:
            raise ValueError("播放清單及略過已下載的設定必須是布林值。")
    for key, maximum in (("concurrent_downloads", 3), ("fragment_connections", 4)):
        if type(result[key]) is not int or not 1 <= result[key] <= maximum:
            raise ValueError(f"{key} 必須介於 1 與 {maximum} 之間。")
    for key in ("output_dir", "cookies_path"):
        path = result[key]
        if not isinstance(path, str) or _has_control(path):
            raise ValueError("資料夾及 Cookies 路徑必須是有效文字。")
        path = path.strip()
        if key == "output_dir" and not path:
            raise ValueError("下載資料夾不能留空。")
        if path:
            try:
                path = str(Path(path).expanduser().absolute())
            except (ValueError, OSError, RuntimeError):
                raise ValueError("資料夾或 Cookies 路徑無效。") from None
        result[key] = path
    return result


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _display(value: Any) -> str:
    if value is None:
        return ""
    result = str(value).strip()
    return "" if result in {"NA", "N/A", "Unknown", "None"} else result[:200]


@dataclass
class _RunningJob:
    cancel_event: threading.Event = field(default_factory=threading.Event)
    process: Any = None
    thread: threading.Thread | None = None
    termination_lock: threading.Lock = field(default_factory=threading.Lock)


class DownloadManager:
    """Own jobs, settings, worker processes, and their private on-disk state.

    ``resolve_tools`` returns absolute executable paths. It is called for each
    job so newly installed or updated components can be used without a restart.
    Per-job settings are captured when the job is added, while queue concurrency
    follows the current setting. Public snapshots never contain process handles.
    """

    def __init__(
        self,
        data_dir: Path,
        resolve_tools: Callable[[], dict[str, str | None]],
        default_output_dir: Path,
    ) -> None:
        self.data_dir = Path(data_dir).expanduser().absolute()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._state_path = self.data_dir / "state.json"
        self._resolve_tools = resolve_tools
        self._condition = threading.Condition(threading.RLock())
        self._jobs: dict[str, dict[str, Any]] = {}
        self._active: dict[str, _RunningJob] = {}
        self._closing = False
        self._last_save = 0.0
        self._settings: dict[str, Any] = {
            "output_dir": str(Path(default_output_dir).expanduser().absolute()),
            "format": "video",
            "quality": "best",
            "playlist": False,
            "skip_existing": True,
            "concurrent_downloads": 2,
            "fragment_connections": 2,
            "cookies_path": "",
        }
        self._load_state()
        with self._condition:
            self._persist_locked(force=True)
        self._scheduler = threading.Thread(target=self._schedule, name="download-queue", daemon=True)
        self._scheduler.start()

    @staticmethod
    def _public(job: dict[str, Any]) -> dict[str, Any]:
        return {key: job[key] for key in PUBLIC_JOB_KEYS}

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return {
                "jobs": [self._public(job) for job in self._jobs.values()],
                "settings": dict(self._settings),
            }

    def _ensure_open_locked(self) -> None:
        if self._closing:
            raise RuntimeError("下載器正在關閉。")

    def add(self, urls: list[str], options: dict[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(urls, list) or not 1 <= len(urls) <= 200:
            raise ValueError("每次請提供 1 至 200 個網址。")
        # Validate the whole request before enqueueing any part of it.
        validated = list(dict.fromkeys(_validate_url(url) for url in urls))
        if not isinstance(options, dict) or set(options) - JOB_OPTION_KEYS:
            raise ValueError("下載選項僅支援格式、畫質、播放清單及略過已下載。")
        with self._condition:
            self._ensure_open_locked()
            captured = _validate_settings(options, self._settings)
            result: list[dict[str, Any]] = []
            added_ids: list[str] = []
            for url in validated:
                duplicate = self._find_active_duplicate_locked(url, captured)
                if duplicate is not None:
                    result.append(self._public(duplicate))
                    continue
                job = {
                    "id": uuid.uuid4().hex,
                    "url": url,
                    "title": url,
                    "status": "queued",
                    "progress": None,
                    "speed": "",
                    "eta": "",
                    "error": "",
                    "output_path": "",
                    "created_at": _now(),
                    **{key: captured[key] for key in JOB_OPTION_KEYS},
                    "_settings": dict(captured),
                }
                self._jobs[job["id"]] = job
                added_ids.append(job["id"])
                result.append(self._public(job))
            try:
                self._persist_locked(force=True)
            except RuntimeError:
                for job_id in added_ids:
                    del self._jobs[job_id]
                raise
            self._condition.notify_all()
            return result

    def _find_active_duplicate_locked(
        self, url: str, settings: dict[str, Any], exclude: str | None = None
    ) -> dict[str, Any] | None:
        for job in self._jobs.values():
            if (
                job["id"] != exclude
                and job["status"] in ACTIVE_STATUSES | {"queued"}
                and job["url"] == url
                and job["_settings"]["output_dir"] == settings["output_dir"]
                and all(job[key] == settings[key] for key in JOB_OPTION_KEYS)
            ):
                return job
        return None

    def cancel(self, job_id: str) -> dict[str, Any]:
        persistence_error = None
        with self._condition:
            self._ensure_open_locked()
            job = self._jobs[job_id]
            if job["status"] not in ACTIVE_STATUSES | {"queued"}:
                return self._public(job)
            job.update(status="canceled", speed="", eta="", error="")
            running = self._active.get(job_id)
            if running is not None:
                running.cancel_event.set()
            try:
                self._persist_locked(force=True)
            except RuntimeError as exc:
                # Even a full disk must not prevent canceling a running FFmpeg.
                persistence_error = exc
            result = self._public(job)
            self._condition.notify_all()
        if running is not None:
            self._terminate_tree(running)
        if persistence_error is not None:
            raise persistence_error
        return result

    def retry(self, job_id: str) -> dict[str, Any]:
        with self._condition:
            self._ensure_open_locked()
            job = self._jobs[job_id]
            if job["status"] not in {"failed", "canceled", "interrupted"}:
                raise ValueError("只有失敗、取消或中斷的工作可以重試。")
            if job_id in self._active:
                raise RuntimeError("上一個下載程序仍在結束中，請稍後重試。")
            if self._find_active_duplicate_locked(job["url"], job["_settings"], exclude=job_id):
                raise RuntimeError("相同設定的網址已在下載佇列中。")
            previous = dict(job)
            # Keep the original destination for partial-file resume. Applying
            # updated credentials here lets a failed login download be repaired.
            job["_settings"] = {
                **job["_settings"],
                "cookies_path": self._settings["cookies_path"],
                "fragment_connections": self._settings["fragment_connections"],
            }
            job.update(status="queued", progress=None, speed="", eta="", error="", output_path="")
            try:
                self._persist_locked(force=True)
            except RuntimeError:
                job.update(previous)
                raise
            result = self._public(job)
            self._condition.notify_all()
            return result

    def clear_finished(self) -> None:
        with self._condition:
            self._ensure_open_locked()
            previous = self._jobs
            self._jobs = {key: job for key, job in previous.items() if job["status"] not in FINISHED_STATUSES}
            try:
                self._persist_locked(force=True)
            except RuntimeError:
                self._jobs = previous
                raise

    def update_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        with self._condition:
            self._ensure_open_locked()
            previous = self._settings
            self._settings = _validate_settings(values, previous)
            try:
                self._persist_locked(force=True)
            except RuntimeError:
                self._settings = previous
                raise
            self._condition.notify_all()
            return dict(self._settings)

    def close(self) -> None:
        with self._condition:
            if self._closing:
                return
            self._closing = True
            active = list(self._active.values())
            for running in active:
                running.cancel_event.set()
            for job in self._jobs.values():
                if job["status"] in ACTIVE_STATUSES | {"queued"}:
                    job.update(status="interrupted", speed="", eta="", error="程式已關閉，可按重試繼續下載。")
            self._persist_background_locked(force=True)
            self._condition.notify_all()
        for running in active:
            self._terminate_tree(running)
        self._scheduler.join(timeout=2)
        deadline = time.monotonic() + 10
        for running in active:
            if running.thread is not None and running.thread is not threading.current_thread():
                running.thread.join(timeout=max(0, deadline - time.monotonic()))

    def _schedule(self) -> None:
        while True:
            with self._condition:
                if self._closing:
                    return
                queued = next((job for job in self._jobs.values() if job["status"] == "queued"), None)
                if queued is None or len(self._active) >= self._settings["concurrent_downloads"]:
                    self._condition.wait(timeout=1)
                    continue
                job_id = queued["id"]
                queued["status"] = "downloading"
                running = _RunningJob()
                self._active[job_id] = running
                worker = threading.Thread(
                    target=self._run, args=(job_id, copy.deepcopy(queued), running),
                    name=f"download-{job_id[:8]}", daemon=True,
                )
                running.thread = worker
                self._persist_background_locked(force=True)
                worker.start()

    def _build_command(self, job: dict[str, Any], tools: dict[str, str | None]) -> list[str]:
        settings = job["_settings"]
        yt_dlp = tools.get("yt_dlp")
        ffmpeg = tools.get("ffmpeg")
        ffprobe = tools.get("ffprobe")
        if not yt_dlp or not Path(yt_dlp).is_file():
            raise RuntimeError("找不到 yt-dlp，請先安裝下載元件。")
        if not ffmpeg or not Path(ffmpeg).is_file() or not ffprobe or not Path(ffprobe).is_file():
            raise RuntimeError("找不到 FFmpeg / ffprobe，請先安裝下載元件。")
        output_dir = Path(settings["output_dir"])
        output_dir.mkdir(parents=True, exist_ok=True)
        profile = f"{job['format']}-{job['quality']}"
        command = [
            str(yt_dlp), "--ignore-config", "--no-simulate", "--newline", "--no-color",
            "--encoding", "utf-8", "--progress", "--progress-delta", "0.5",
            "--ffmpeg-location", str(ffmpeg),
            "--concurrent-fragments", str(settings["fragment_connections"]),
            "--retries", "3", "--fragment-retries", "3", "--socket-timeout", "30",
            "--windows-filenames", "--trim-filenames", "200", "--continue",
            "--paths", str(output_dir),
            "--output", f"%(title).150B [%(id)s] [{profile}].%(ext)s",
            "--yes-playlist" if job["playlist"] else "--no-playlist",
            "--progress-template",
            'download:' + PROGRESS_MARKER + '{"status":%(progress.status)j,"downloaded":%(progress.downloaded_bytes)j,"total":%(progress.total_bytes)j,"estimated":%(progress.total_bytes_estimate)j,"percent":%(progress._percent_str)j,"speed":%(progress._speed_str)j,"eta":%(progress._eta_str)j}',
            "--progress-template", 'postprocess:' + POSTPROCESS_MARKER + '{"status":%(progress.status)j}',
            "--print", 'before_dl:' + INFO_MARKER + '{"title":%(title)j}',
            "--print", "after_move:" + FILE_MARKER + "%(filepath)j",
        ]
        if tools.get("deno"):
            command.extend(["--js-runtimes", f"deno:{tools['deno']}"])
        elif tools.get("node"):
            command.extend(["--js-runtimes", f"node:{tools['node']}"])
        if job["format"] == "video":
            limit = "" if job["quality"] == "best" else f"[height<={job['quality']}]"
            command.extend(["--format", f"bv*{limit}+ba/b{limit}"])
        else:
            audio_format = "bestaudio[ext=m4a]/bestaudio/best" if job["format"] == "m4a" else "bestaudio/best"
            command.extend(["--format", audio_format, "--extract-audio", "--audio-format", job["format"], "--audio-quality", "0"])
        if job["skip_existing"]:
            archive_dir = self.data_dir / "archives"
            archive_dir.mkdir(parents=True, exist_ok=True)
            command.extend(["--download-archive", str(archive_dir / f"{profile}.txt")])
        if settings["cookies_path"]:
            cookies_path = Path(settings["cookies_path"])
            if not cookies_path.is_file():
                raise ValueError("找不到指定的 Cookies 檔案，請在設定中重新選擇。")
            command.extend(["--cookies", str(cookies_path)])
        # The explicit separator prevents a URL from being interpreted as an option.
        command.extend(["--", job["url"]])
        return command

    def _run(self, job_id: str, job: dict[str, Any], running: _RunningJob) -> None:
        errors: deque[str] = deque(maxlen=8)
        process = None
        try:
            if running.cancel_event.is_set():
                return
            command = self._build_command(job, self._resolve_tools())
            if running.cancel_event.is_set():
                return
            kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
                "text": True, "encoding": "utf-8", "errors": "replace", "bufsize": 1,
                "shell": False, "cwd": str(self.data_dir),
            }
            if os.name == "nt":
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            else:
                kwargs["start_new_session"] = True
            process = subprocess.Popen(command, **kwargs)
            with self._condition:
                running.process = process
            if running.cancel_event.is_set():
                self._terminate_tree(running)
            assert process.stdout is not None
            for raw_line in process.stdout:
                if running.cancel_event.is_set():
                    break
                line = raw_line.rstrip("\r\n")
                if not self._parse_line(job_id, line):
                    if line.startswith("ERROR:") or "error:" in line.lower():
                        errors.append(self._safe_error(line))
                    elif line.startswith(("[Merger]", "[ExtractAudio]", "[VideoConvertor]", "[Fixup")):
                        self._update_job(job_id, status="processing", speed="", eta="")
            if running.cancel_event.is_set():
                self._terminate_tree(running)
            return_code = process.wait()
            if not running.cancel_event.is_set():
                if return_code == 0:
                    self._update_job(job_id, force=True, status="completed", progress=100.0, speed="", eta="", error="")
                else:
                    reason = "\n".join(errors) or f"yt-dlp 結束代碼 {return_code}。請檢查網址、網路或 Cookies 設定後重試。"
                    self._update_job(job_id, force=True, status="failed", speed="", eta="", error=reason)
        except Exception as exc:
            if process is not None:
                self._terminate_tree(running)
            if not running.cancel_event.is_set():
                self._update_job(job_id, force=True, status="failed", speed="", eta="", error=self._safe_error(str(exc)))
        finally:
            if process is not None and process.stdout is not None:
                try:
                    process.stdout.close()
                except OSError:
                    pass
            with self._condition:
                self._active.pop(job_id, None)
                self._persist_background_locked(force=True)
                self._condition.notify_all()

    @staticmethod
    def _safe_error(message: str) -> str:
        # yt-dlp can include signed URLs in network errors. Do not persist them.
        message = re.sub(r"https?://[^\s]+", "[網址]", message)
        message = "".join(char for char in message if not _has_control(char) or char == "\n")
        return message[:1500] or "下載失敗，請檢查下載元件與設定後重試。"

    def _parse_line(self, job_id: str, line: str) -> bool:
        try:
            if line.startswith(INFO_MARKER):
                info = json.loads(line[len(INFO_MARKER):])
                if isinstance(info, dict):
                    self._update_job(job_id, title=str(info.get("title") or "影片")[:1000], status="downloading", progress=None, speed="", eta="")
                return True
            if line.startswith(FILE_MARKER):
                path = json.loads(line[len(FILE_MARKER):])
                if isinstance(path, str):
                    self._update_job(job_id, force=True, output_path=path, status="processing", speed="", eta="")
                return True
            if line.startswith(POSTPROCESS_MARKER):
                self._update_job(job_id, status="processing", speed="", eta="")
                return True
            if line.startswith(PROGRESS_MARKER):
                info = json.loads(line[len(PROGRESS_MARKER):])
                if not isinstance(info, dict):
                    return True
                downloaded = _number(info.get("downloaded"))
                total = _number(info.get("total")) or _number(info.get("estimated"))
                percent = None
                if downloaded is not None and total is not None and total > 0:
                    percent = downloaded * 100 / total
                else:
                    match = re.search(r"([\d.]+)%", _display(info.get("percent")))
                    if match:
                        percent = _number(match.group(1))
                if percent is not None:
                    percent = round(max(0.0, min(100.0, percent)), 1)
                finished = info.get("status") == "finished"
                self._update_job(
                    job_id, status="processing" if finished else "downloading",
                    progress=100.0 if finished else percent,
                    speed="" if finished else _display(info.get("speed")),
                    eta="" if finished else _display(info.get("eta")),
                )
                return True
        except (ValueError, TypeError, OverflowError):
            # Unrecognized output should never crash or accidentally complete a job.
            return True
        return False

    def _update_job(self, job_id: str, force: bool = False, **changes: Any) -> None:
        with self._condition:
            job = self._jobs.get(job_id)
            if job is None or job["status"] in FINISHED_STATUSES:
                return
            job.update(changes)
            self._persist_background_locked(force=force)

    @staticmethod
    def _terminate_tree(running: _RunningJob) -> None:
        with running.termination_lock:
            process = running.process
            if process is None or process.poll() is not None:
                return
            try:
                if os.name == "nt":
                    # /T is essential: killing only yt-dlp can leave FFmpeg running.
                    subprocess.run(
                        ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        shell=False, creationflags=subprocess.CREATE_NO_WINDOW, timeout=10, check=False,
                    )
                else:
                    import signal
                    os.killpg(process.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def _load_state(self) -> None:
        if not self._state_path.is_file():
            return
        try:
            saved = json.loads(self._state_path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict) or saved.get("schema") != 1:
                raise ValueError("Unknown state format")
            settings = _validate_settings(saved.get("settings", {}), self._settings)
            jobs = saved.get("jobs", [])
            if not isinstance(jobs, list):
                raise ValueError("Invalid job history")
            restored: dict[str, dict[str, Any]] = {}
            for item in jobs:
                if not isinstance(item, dict) or not all(key in item for key in PUBLIC_JOB_KEYS):
                    continue
                try:
                    job = self._public(item)
                    if not isinstance(job["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", job["id"]):
                        continue
                    job["url"] = _validate_url(job["url"])
                    if job["status"] not in ALL_STATUSES:
                        continue
                    job_settings = _validate_settings(item.get("_settings", {}), settings)
                    job_settings = _validate_settings({key: job[key] for key in JOB_OPTION_KEYS}, job_settings)
                    job["_settings"] = job_settings
                    progress = _number(job["progress"])
                    job["progress"] = None if progress is None else max(0.0, min(100.0, progress))
                    for key in ("title", "speed", "eta", "error", "output_path", "created_at"):
                        if not isinstance(job[key], str):
                            raise ValueError("Invalid history text")
                    if job["status"] in ACTIVE_STATUSES | {"queued"}:
                        job.update(status="interrupted", speed="", eta="", error="上次下載尚未完成，可按重試繼續下載。")
                    restored[job["id"]] = job
                except (ValueError, TypeError):
                    continue
            self._settings = settings
            self._jobs = restored
        except (ValueError, TypeError, OSError):
            # Preserve a damaged file for recovery instead of discarding its bytes.
            backup = self.data_dir / f"state.corrupt-{uuid.uuid4().hex[:8]}.json"
            try:
                self._state_path.replace(backup)
            except OSError as exc:
                raise RuntimeError("下載記錄無法讀取，且無法建立備份。請檢查資料夾權限。") from exc

    def _persist_locked(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_save < 1:
            return
        temporary: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.data_dir,
                prefix="state-", suffix=".tmp", delete=False,
            ) as handle:
                temporary = handle.name
                json.dump({"schema": 1, "settings": self._settings, "jobs": list(self._jobs.values())}, handle, ensure_ascii=False, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._state_path)
            self._last_save = now
        except (OSError, ValueError) as exc:
            raise RuntimeError("無法保存下載記錄，請檢查剩餘空間及資料夾權限。") from exc
        finally:
            if temporary is not None:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass

    def _persist_background_locked(self, force: bool = False) -> None:
        try:
            self._persist_locked(force=force)
        except RuntimeError:
            # The live queue remains usable when a disk temporarily becomes full.
            # Foreground mutations still return the actionable persistence error.
            pass
