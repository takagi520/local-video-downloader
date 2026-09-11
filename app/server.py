"""Loopback-only HTTP application and Windows launcher."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import __version__
from .download_manager import DownloadManager
from .engine_manager import EngineManager

STATIC_DIR = Path(__file__).resolve().parent / 'static'
ACTIVE = {'queued', 'downloading', 'processing'}


class InstanceGuard:
    def __init__(self, directory):
        self.file = (directory / 'instance.lock').open('a+b')
        # Windows denies reads of a region locked by the first instance.
        # Inspect the length without reading that byte before acquiring it.
        self.file.seek(0, os.SEEK_END)
        if self.file.tell() == 0:
            self.file.write(b'0')
            self.file.flush()
        self.file.seek(0)
        self.acquired = False
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.acquired = True
        except OSError:
            pass

    def close(self):
        self.file.close()


class LocalApp:
    def __init__(self, data_dir, tools_dir=None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.engines = EngineManager(self.data_dir, tools_dir)
        self.manager = DownloadManager(self.data_dir, self.engines.resolve, Path.home() / 'Downloads' / 'LocalVideoDownloader')
        self.token = secrets.token_urlsafe(32)
        self.last_contact = time.monotonic()
        self.shutdown_requested = threading.Event()
        self.server = None
        self.operation_lock = threading.Lock()

    def snapshot(self):
        return {**self.manager.snapshot(), 'tools': self.engines.snapshot(), 'version': __version__}

    def shutdown(self):
        if not self.shutdown_requested.is_set():
            self.shutdown_requested.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def close(self):
        self.engines.close()
        self.manager.close()


def choose_folder():
    if os.name != 'nt':
        raise RuntimeError('請直接輸入儲存資料夾的完整路徑。')
    script = """Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$picker = New-Object System.Windows.Forms.FolderBrowserDialog
$picker.Description = '選擇下載資料夾'
$picker.ShowNewFolderButton = $true
if ($picker.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Write($picker.SelectedPath) }
$picker.Dispose()
"""
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-STA', '-EncodedCommand', encoded],
                            capture_output=True, encoding='utf-8', errors='replace', timeout=180,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise RuntimeError('無法開啟資料夾選擇器，請直接輸入路徑。')
    return result.stdout.strip().lstrip('\ufeff')


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'LocalVideoDownloader'

        def log_message(self, *_args):
            pass

        def send_body(self, status, data, content_type='application/json; charset=utf-8'):
            payload = json.dumps(data, ensure_ascii=False).encode('utf-8') if isinstance(data, (dict, list)) else data
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            try:
                self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def validate(self, auth=True):
            expected = f'127.0.0.1:{self.server.server_port}'
            if self.headers.get('Host') != expected:
                self.send_body(403, {'error': '不允許的主機。'})
                return False
            origin = self.headers.get('Origin')
            if origin and origin != 'http://' + expected:
                self.send_body(403, {'error': '不允許跨網站存取。'})
                return False
            if auth and not secrets.compare_digest(self.headers.get('X-App-Token', ''), app.token):
                self.send_body(401, {'error': '連線已失效，請從桌面捷徑重新開啟程式。'})
                return False
            if auth:
                app.last_contact = time.monotonic()
            return True

        def do_GET(self):
            path = urlsplit(self.path).path
            if not self.validate(auth=path.startswith('/api/')):
                return
            if path == '/api/state':
                self.send_body(200, app.snapshot())
                return
            if path == '/api/health':
                self.send_body(200, {'ok': True, 'version': __version__})
                return
            files = {'/': 'index.html', '/index.html': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css', '/favicon.svg': 'favicon.svg'}
            name = files.get(path)
            if not name:
                self.send_body(404, {'error': '找不到此頁面。'})
                return
            try:
                content = (STATIC_DIR / name).read_bytes()
                mime = {'index.html': 'text/html', 'app.js': 'text/javascript', 'style.css': 'text/css', 'favicon.svg': 'image/svg+xml'}[name]
                self.send_body(200, content, mime + '; charset=utf-8')
            except OSError:
                self.send_body(500, {'error': '介面檔案缺失，請重新安裝。'})

        def do_POST(self):
            if not self.validate():
                return
            with app.operation_lock:
                self.handle_post()

        def handle_post(self):
            try:
                if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
                    raise ValueError('需要 JSON 格式。')
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2 * 1024 * 1024:
                    raise ValueError('資料大小不正確。')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('資料格式不正確。')
                path = urlsplit(self.path).path
                if path == '/api/jobs':
                    if not app.engines.snapshot()['ready']:
                        raise RuntimeError('請先安裝下載元件。')
                    if app.engines.snapshot()['running']:
                        raise RuntimeError('元件更新中，請稍候再新增下載。')
                    self.send_body(201, {'jobs': app.manager.add(body.get('urls'), body.get('options', {}))})
                elif path.startswith('/api/jobs/') and path.count('/') == 4:
                    _, _, _, job_id, action = path.split('/')
                    if action == 'cancel':
                        result = app.manager.cancel(job_id)
                    elif action == 'retry':
                        if app.engines.snapshot()['running']:
                            raise RuntimeError('元件更新中，請稍候再重試。')
                        result = app.manager.retry(job_id)
                    else:
                        raise KeyError(action)
                    self.send_body(200, {'job': result})
                elif path == '/api/settings':
                    self.send_body(200, {'settings': app.manager.update_settings(body)})
                elif path == '/api/jobs/clear':
                    app.manager.clear_finished()
                    self.send_body(200, {'ok': True})
                elif path == '/api/tools/install':
                    if any(j['status'] in ACTIVE for j in app.manager.snapshot()['jobs']):
                        raise RuntimeError('請等候下載完成，或先取消佇列，再更新元件。')
                    app.engines.install()
                    self.send_body(202, {'ok': True})
                elif path == '/api/pick-folder':
                    self.send_body(200, {'path': choose_folder()})
                elif path == '/api/open-output':
                    target = Path(app.manager.snapshot()['settings']['output_dir']).resolve()
                    target.mkdir(parents=True, exist_ok=True)
                    if os.name == 'nt':
                        subprocess.Popen(['explorer.exe', str(target)], creationflags=subprocess.CREATE_NO_WINDOW)
                    else:
                        raise RuntimeError('自動開啟資料夾目前只支援 Windows。')
                    self.send_body(200, {'ok': True})
                elif path == '/api/shutdown':
                    self.send_body(200, {'ok': True})
                    app.shutdown()
                else:
                    raise KeyError(path)
            except (ValueError, TypeError) as exc:
                self.send_body(400, {'error': str(exc) or '資料格式不正確。'})
            except KeyError:
                self.send_body(404, {'error': '找不到這個下載項目。'})
            except RuntimeError as exc:
                self.send_body(409, {'error': str(exc)})
            except Exception:
                self.send_body(500, {'error': '操作失敗，請檢查資料夾權限或重新開啟程式。'})

    return Handler


def make_server(app, port=0):
    server = ThreadingHTTPServer(('127.0.0.1', port), make_handler(app))
    server.daemon_threads = True
    app.server = server
    return server


def main():
    parser = argparse.ArgumentParser(description='Local Video Downloader')
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--tools-dir', type=Path, help='Use tools from an existing local folder')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--no-idle-exit', action='store_true')
    args = parser.parse_args()
    data_dir = args.data_dir or Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local' / 'share')) / 'LocalVideoDownloader'
    data_dir.mkdir(parents=True, exist_ok=True)
    guard = InstanceGuard(data_dir)
    session_file = data_dir / 'session.json'
    if not guard.acquired:
        for _ in range(20):
            try:
                session = json.loads(session_file.read_text('utf-8'))
                url = f"http://127.0.0.1:{int(session['port'])}/"
                req = urllib.request.Request(url + 'api/health', headers={'X-App-Token': session['token']})
                with urllib.request.urlopen(req, timeout=1) as response:
                    if json.load(response).get('ok'):
                        if not args.no_browser:
                            webbrowser.open(url + '#token=' + session['token'])
                        guard.close()
                        return
            except (OSError, ValueError, KeyError):
                time.sleep(0.15)
        guard.close()
        return
    app = None
    try:
        app = LocalApp(data_dir, args.tools_dir)
        server = make_server(app, args.port)
        url = f'http://127.0.0.1:{server.server_port}/'
        temp = session_file.with_suffix('.tmp')
        temp.write_text(json.dumps({'port': server.server_port, 'token': app.token}), encoding='utf-8')
        os.replace(temp, session_file)
        if os.name != 'nt':
            os.chmod(session_file, 0o600)
        if not args.no_browser:
            threading.Timer(0.25, lambda: webbrowser.open(url + '#token=' + app.token)).start()
        if sys.stdout:
            print(f'Local Video Downloader listening at {url}', flush=True)
        def monitor():
            while not app.shutdown_requested.wait(5):
                if args.no_idle_exit or time.monotonic() - app.last_contact < 90:
                    continue
                state = app.snapshot()
                if not state['tools']['running'] and not any(j['status'] in ACTIVE for j in state['jobs']):
                    app.shutdown()
        threading.Thread(target=monitor, daemon=True).start()
        server.serve_forever(poll_interval=0.25)
        server.server_close()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        if os.name == 'nt':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f'無法啟動影音下載器：{exc}', '影音下載器', 0x10)
        elif sys.stderr:
            print(f'Failed to start: {exc}', file=sys.stderr)
    finally:
        if app:
            app.shutdown_requested.set()
            app.close()
        session_file.unlink(missing_ok=True)
        guard.close()
