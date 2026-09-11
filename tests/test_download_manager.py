"""Offline queue/process integration tests; these never download media."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid

from app.download_manager import (
    DownloadManager, FILE_MARKER, INFO_MARKER, PROGRESS_MARKER, _RunningJob,
)


class _Output:
    def __init__(self, owner):
        self.owner = owner
        self.lines = queue.Queue()

    def __iter__(self):
        return self

    def __next__(self):
        line = self.lines.get(timeout=10)
        if line is None:
            raise StopIteration
        return line

    def close(self):
        pass


class _Process:
    next_pid = 100000

    def __init__(self):
        type(self).next_pid += 1
        self.pid = self.next_pid
        self.returncode = None
        self.stdout = _Output(self)
        self.finished = threading.Event()

    def feed(self, line):
        self.stdout.lines.put(line + "\n")

    def end(self, code=0):
        self.returncode = code
        self.finished.set()
        self.stdout.lines.put(None)

    def wait(self, timeout=None):
        if not self.finished.wait(timeout=timeout if timeout is not None else 10):
            raise subprocess.TimeoutExpired("fake-yt-dlp", timeout)
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        self.end(-1)


class DownloadManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        tool_dir = self.root / "tools"
        tool_dir.mkdir()
        self.tools = {}
        for name in ("yt_dlp", "ffmpeg", "ffprobe", "deno", "node"):
            path = tool_dir / f"{name}.exe"
            path.touch()
            self.tools[name] = str(path)
        self.manager = DownloadManager(self.root / "data", lambda: dict(self.tools), self.root / "output")
        self.addCleanup(self.manager.close)
        self.processes = []
        self.spawn_calls = []
        self.spawn_lock = threading.Lock()
        self.popen = mock.patch("app.download_manager.subprocess.Popen", side_effect=self.spawn).start()
        self.addCleanup(mock.patch.stopall)
        # Unit tests control fake process termination without ever calling taskkill
        # on a real machine PID. The actual Windows taskkill command is tested below.
        self.terminate = mock.patch.object(self.manager, "_terminate_tree", side_effect=self.terminate_fake).start()
        # Ensure workers are closed while the subprocess replacements still exist.
        self.addCleanup(self.manager.close)

    def spawn(self, command, **kwargs):
        process = _Process()
        with self.spawn_lock:
            self.spawn_calls.append((command, kwargs))
            self.processes.append(process)
        return process

    @staticmethod
    def terminate_fake(running):
        if running.process is not None and running.process.poll() is None:
            running.process.kill()

    def until(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for a queue state")

    def job(self, job_id):
        return next(job for job in self.manager.snapshot()["jobs"] if job["id"] == job_id)

    def start_job(self, options=None, url="https://example.com/video?id=first"):
        index = len(self.processes)
        job = self.manager.add([url], options or {})[0]
        self.until(lambda: len(self.processes) > index)
        return job, self.processes[index], self.spawn_calls[index]

    def test_safe_video_command_and_completion_after_process_exit(self):
        job, process, (args, kwargs) = self.start_job({"quality": "1080"})
        for required in ("--ignore-config", "--no-simulate", "--no-color", "--newline", "--no-playlist", "--progress-template"):
            self.assertIn(required, args)
        self.assertEqual(args[args.index("--ffmpeg-location") + 1], self.tools["ffmpeg"])
        self.assertEqual(args[args.index("--js-runtimes") + 1], f"deno:{self.tools['deno']}")
        self.assertEqual(args[args.index("--format") + 1], "bv*[height<=1080]+ba/b[height<=1080]")
        self.assertEqual(args[-2:], ["--", job["url"]])
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        if os.name == "nt":
            self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
        process.feed(INFO_MARKER + json.dumps({"title": "測試影片 & 中文"}))
        process.feed(PROGRESS_MARKER + json.dumps({"status": "downloading", "downloaded": 25, "total": 100, "speed": " 2.00MiB/s ", "eta": " 00:03 "}))
        self.until(lambda: self.job(job["id"])["progress"] == 25)
        self.assertEqual(self.job(job["id"])["speed"], "2.00MiB/s")
        self.assertEqual(self.job(job["id"])["title"], "測試影片 & 中文")
        final_path = str(self.root / "output" / "測試影片.mp4")
        process.feed(FILE_MARKER + json.dumps(final_path))
        self.until(lambda: self.job(job["id"])["status"] == "processing")
        self.assertEqual(self.job(job["id"])["output_path"], final_path)
        # An after_move marker does not prove that an entire playlist succeeded.
        self.assertNotEqual(self.job(job["id"])["status"], "completed")
        process.end(0)
        self.until(lambda: self.job(job["id"])["status"] == "completed")
        self.assertEqual(self.job(job["id"])["progress"], 100)

    def test_audio_profiles_have_separate_archives_and_node_fallback(self):
        self.tools["deno"] = None
        video, video_process, (video_args, _) = self.start_job({"quality": "720"})
        mp3, mp3_process, (mp3_args, _) = self.start_job({"format": "mp3", "quality": "720", "playlist": True})
        self.assertIn("--yes-playlist", mp3_args)
        self.assertNotIn("--no-playlist", mp3_args)
        self.assertIn("--extract-audio", mp3_args)
        self.assertEqual(mp3_args[mp3_args.index("--audio-format") + 1], "mp3")
        self.assertEqual(mp3_args[mp3_args.index("--js-runtimes") + 1], f"node:{self.tools['node']}")
        video_archive = Path(video_args[video_args.index("--download-archive") + 1])
        audio_archive = Path(mp3_args[mp3_args.index("--download-archive") + 1])
        self.assertEqual(video_archive.name, "video-720.txt")
        self.assertEqual(audio_archive.name, "mp3-720.txt")
        self.assertNotEqual(video_archive, audio_archive)
        video_process.end()
        mp3_process.end()
        self.until(lambda: all(job["status"] == "completed" for job in self.manager.snapshot()["jobs"]))
        _, m4a_process, (m4a_args, _) = self.start_job({"format": "m4a", "skip_existing": False})
        self.assertNotIn("--download-archive", m4a_args)
        self.assertEqual(m4a_args[m4a_args.index("--audio-format") + 1], "m4a")
        self.assertEqual(m4a_args[m4a_args.index("--format") + 1], "bestaudio[ext=m4a]/bestaudio/best")
        m4a_process.end()

    def test_invalid_batch_is_atomic_and_options_are_strict(self):
        invalid = [
            "ftp://example.com/v", "https://user:secret@example.com/v", "https:///missing-host",
            "https://example.com/v\n--exec=bad", "https://example.com:99999/v", "--exec=bad",
        ]
        for url in invalid:
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.manager.add(["https://example.com/good", url], {})
        with self.assertRaises(ValueError):
            self.manager.add(["https://example.com/v"] * 201, {})
        with self.assertRaises(ValueError):
            self.manager.add(["https://example.com/v"], {"output_dir": "other"})
        with self.assertRaises(ValueError):
            self.manager.add(["https://example.com/v"], {"playlist": "false"})
        self.assertEqual(self.manager.snapshot()["jobs"], [])
        self.assertEqual(self.spawn_calls, [])

    def test_queue_concurrency_and_cancel_queued_and_running(self):
        self.manager.update_settings({"concurrent_downloads": 1})
        first, process, _ = self.start_job()
        second = self.manager.add(["https://example.com/second"], {})[0]
        self.assertEqual(self.job(second["id"])["status"], "queued")
        self.manager.cancel(second["id"])
        self.assertEqual(self.job(second["id"])["status"], "canceled")
        self.assertEqual(len(self.processes), 1)
        self.manager.cancel(first["id"])
        self.until(lambda: first["id"] not in self.manager._active)
        self.assertEqual(process.poll(), -1)
        self.assertEqual(self.job(first["id"])["status"], "canceled")
        self.manager.retry(second["id"])
        self.until(lambda: len(self.processes) == 2)
        self.processes[1].end()
        self.until(lambda: self.job(second["id"])["status"] == "completed")

    def test_parallel_limit_can_be_changed_without_interrupting_jobs(self):
        self.manager.update_settings({"concurrent_downloads": 1})
        jobs = self.manager.add([f"https://example.com/{index}" for index in range(4)], {})
        self.until(lambda: len(self.processes) == 1)
        self.manager.update_settings({"concurrent_downloads": 3})
        self.until(lambda: len(self.processes) == 3)
        self.assertEqual(self.job(jobs[3]["id"])["status"], "queued")
        self.processes[0].end()
        self.until(lambda: len(self.processes) == 4)

    def test_failed_exit_remains_failed_even_after_a_file_marker(self):
        job, process, _ = self.start_job({"playlist": True})
        process.feed(FILE_MARKER + json.dumps(str(self.root / "output" / "first.mp4")))
        process.feed("ERROR: next item unavailable https://example.com/private?token=secret")
        process.end(1)
        self.until(lambda: self.job(job["id"])["status"] == "failed")
        failure = self.job(job["id"])
        self.assertIn("next item unavailable", failure["error"])
        self.assertNotIn("token=secret", failure["error"])
        self.until(lambda: job["id"] not in self.manager._active)
        self.manager.retry(job["id"])
        self.until(lambda: len(self.processes) == 2)
        self.processes[1].end(0)
        self.until(lambda: self.job(job["id"])["status"] == "completed")
        self.assertEqual(self.job(job["id"])["error"], "")

    def test_restart_never_automatically_starts_unfinished_jobs(self):
        job, process, _ = self.start_job()
        self.manager.close()
        self.assertEqual(process.poll(), -1)
        self.assertEqual(self.job(job["id"])["status"], "interrupted")
        state_path = self.root / "data" / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        restored_jobs = []
        for status in ("queued", "downloading", "processing", "completed"):
            restored = dict(state["jobs"][0])
            restored.update(id=uuid.uuid4().hex, status=status)
            restored_jobs.append(restored)
        state["jobs"] = restored_jobs
        state_path.write_text(json.dumps(state), encoding="utf-8")
        restored_manager = DownloadManager(self.root / "data", lambda: self.tools, self.root / "unused")
        self.addCleanup(restored_manager.close)
        statuses = [job["status"] for job in restored_manager.snapshot()["jobs"]]
        self.assertEqual(statuses, ["interrupted", "interrupted", "interrupted", "completed"])
        self.assertEqual(len(self.processes), 1)
        self.assertEqual(restored_manager.snapshot()["settings"]["output_dir"], str(self.root / "output"))

    def test_missing_tools_fail_with_an_actionable_error(self):
        self.tools["ffmpeg"] = None
        job = self.manager.add(["https://example.com/video"], {})[0]
        self.until(lambda: self.job(job["id"])["status"] == "failed")
        self.assertIn("FFmpeg", self.job(job["id"])["error"])
        self.assertEqual(self.spawn_calls, [])

    def test_settings_validation_and_cookie_path_is_opt_in(self):
        for values in ({"output_dir": "  "}, {"format": "exe"}, {"quality": "480"}, {"concurrent_downloads": True}, {"concurrent_downloads": 4}, {"fragment_connections": 0}, {"unknown": 1}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.manager.update_settings(values)
        cookie_path = self.root / "my-selected-cookies.txt"
        cookie_path.touch()
        self.manager.update_settings({"cookies_path": str(cookie_path), "fragment_connections": 4})
        _, process, (args, _) = self.start_job()
        self.assertEqual(args[args.index("--cookies") + 1], str(cookie_path))
        self.assertEqual(args[args.index("--concurrent-fragments") + 1], "4")
        process.end()

    def test_duplicate_active_urls_do_not_race_for_the_same_files(self):
        first, process, _ = self.start_job()
        result = self.manager.add([first["url"], first["url"]], {})
        self.assertEqual([job["id"] for job in result], [first["id"]])
        self.assertEqual(len(self.manager.snapshot()["jobs"]), 1)
        process.end()

    def test_cancel_during_process_start_does_not_leave_a_child_running(self):
        entering_spawn = threading.Event()
        allow_spawn = threading.Event()
        self.addCleanup(allow_spawn.set)

        def delayed_spawn(command, **kwargs):
            entering_spawn.set()
            self.assertTrue(allow_spawn.wait(timeout=3))
            return self.spawn(command, **kwargs)

        self.popen.side_effect = delayed_spawn
        job = self.manager.add(["https://example.com/slow-start"], {})[0]
        self.assertTrue(entering_spawn.wait(timeout=3))
        self.manager.cancel(job["id"])
        allow_spawn.set()
        self.until(lambda: len(self.processes) == 1 and self.processes[0].poll() == -1)
        self.until(lambda: job["id"] not in self.manager._active)
        self.assertEqual(self.job(job["id"])["status"], "canceled")

    def test_retry_uses_updated_cookies_and_keeps_destination_for_resume(self):
        job, process, _ = self.start_job()
        process.end(1)
        self.until(lambda: job["id"] not in self.manager._active)
        cookie_path = self.root / "new-selected-cookies.txt"
        cookie_path.touch()
        self.manager.update_settings({
            "cookies_path": str(cookie_path), "fragment_connections": 3,
            "output_dir": str(self.root / "new-output"),
        })
        self.manager.retry(job["id"])
        self.until(lambda: len(self.processes) == 2)
        args = self.spawn_calls[1][0]
        self.assertEqual(args[args.index("--cookies") + 1], str(cookie_path))
        self.assertEqual(args[args.index("--concurrent-fragments") + 1], "3")
        self.assertEqual(args[args.index("--paths") + 1], str(self.root / "output"))
        self.processes[1].end()

    def test_cancel_still_stops_process_if_history_cannot_be_written(self):
        job, process, _ = self.start_job()
        with mock.patch.object(self.manager, "_persist_locked", side_effect=RuntimeError("disk full")):
            with self.assertRaisesRegex(RuntimeError, "disk full"):
                self.manager.cancel(job["id"])
        self.assertEqual(process.poll(), -1)
        self.assertEqual(self.job(job["id"])["status"], "canceled")

    def test_malformed_progress_does_not_complete_or_break_download(self):
        job, process, _ = self.start_job()
        process.feed(PROGRESS_MARKER + "{bad json")
        process.feed(PROGRESS_MARKER + json.dumps({"status": "downloading", "percent": "  63.2%", "speed": "NA", "eta": None}))
        self.until(lambda: self.job(job["id"])["progress"] == 63.2)
        self.assertEqual(self.job(job["id"])["status"], "downloading")
        self.assertEqual(self.job(job["id"])["speed"], "")
        process.end()

    def test_finished_history_clear_does_not_remove_active_jobs(self):
        first, process, _ = self.start_job()
        second = self.manager.add(["https://example.com/second"], {})[0]
        self.until(lambda: len(self.processes) == 2)
        process.end()
        self.until(lambda: self.job(first["id"])["status"] == "completed")
        self.manager.clear_finished()
        self.assertEqual([job["id"] for job in self.manager.snapshot()["jobs"]], [second["id"]])
        snapshot = self.manager.snapshot()
        snapshot["settings"]["format"] = "invalid"
        snapshot["jobs"][0]["status"] = "completed"
        self.assertEqual(self.manager.snapshot()["settings"]["format"], "video")
        self.assertEqual(self.job(second["id"])["status"], "downloading")

    @unittest.skipUnless(os.name == "nt", "Windows-specific process-tree termination")
    def test_windows_cancel_terminates_the_entire_tree_without_console(self):
        process = _Process()
        running = _RunningJob(process=process)
        with mock.patch("app.download_manager.subprocess.run", side_effect=lambda *args, **kwargs: process.end(-1)) as kill:
            DownloadManager._terminate_tree(running)
        args, kwargs = kill.call_args
        self.assertEqual(args[0], ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"])
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)

    def test_corrupt_history_is_backed_up(self):
        self.manager.close()
        state_path = self.root / "data" / "state.json"
        state_path.write_text("not valid JSON", encoding="utf-8")
        restored = DownloadManager(self.root / "data", lambda: self.tools, self.root / "output")
        self.addCleanup(restored.close)
        self.assertEqual(restored.snapshot()["jobs"], [])
        backups = list((self.root / "data").glob("state.corrupt-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "not valid JSON")


if __name__ == "__main__":
    unittest.main()
