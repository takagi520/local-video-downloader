"""Fetch unmodified external tools from their publishers, never from this app's release."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import threading
import urllib.request
import zipfile
from pathlib import Path


class EngineManager:
    def __init__(self, data_dir: Path, external_dir: Path | None = None):
        self.tools_dir = data_dir / 'tools'
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self.external_dir = external_dir
        self.lock = threading.RLock()
        self._state = {'running': False, 'message': '', 'progress': None, 'error': ''}
        self.worker = None
        self.stop = threading.Event()

    def resolve(self) -> dict:
        result = {}
        for key, name in [('yt_dlp', 'yt-dlp'), ('ffmpeg', 'ffmpeg'), ('ffprobe', 'ffprobe'), ('deno', 'deno')]:
            filename = name + ('.exe' if os.name == 'nt' else '')
            candidates = [self.tools_dir / filename]
            if self.external_dir:
                candidates += [self.external_dir / filename, self.external_dir / 'bin' / filename,
                               self.external_dir / 'ffmpeg' / 'bin' / filename]
            result[key] = next((str(p.resolve()) for p in candidates if p.is_file()), None)
        result['node'] = shutil.which('node')
        return result

    def snapshot(self) -> dict:
        paths = self.resolve()
        with self.lock:
            state = dict(self._state)
        try:
            versions = json.loads((self.tools_dir / 'versions.json').read_text('utf-8'))
        except (OSError, ValueError):
            versions = {}
        state.update({'ready': all(paths.get(k) for k in ('yt_dlp', 'ffmpeg', 'ffprobe'))
                      and bool(paths.get('deno') or paths.get('node')),
                      'items': [{'id': k, 'available': bool(paths[k]), 'version': versions.get(k, {}).get('version', '')}
                                for k in ('yt_dlp', 'ffmpeg', 'ffprobe', 'deno')]})
        return state

    def install(self):
        if os.name != 'nt':
            raise RuntimeError('自動安裝元件目前只支援 Windows x64。')
        if sys.maxsize <= 2**32:
            raise RuntimeError('請使用 Windows 64 位元版本。')
        with self.lock:
            if self._state['running']:
                raise RuntimeError('元件安裝正在進行。')
            self._state = {'running': True, 'message': '正在取得版本資訊…', 'progress': 0, 'error': ''}
            self.worker = threading.Thread(target=self._install, daemon=True, name='tool-installer')
            self.worker.start()

    def _update(self, **values):
        with self.lock:
            self._state.update(values)

    @staticmethod
    def _open(url):
        if not url.startswith(('https://api.github.com/', 'https://github.com/', 'https://raw.githubusercontent.com/')):
            raise ValueError('元件來源不在允許清單內。')
        request = urllib.request.Request(url, headers={'User-Agent': 'LocalVideoDownloader/0.1.0', 'Accept': 'application/vnd.github+json'})
        return urllib.request.urlopen(request, timeout=40)

    def _download(self, asset, target):
        digest = asset.get('digest', '') or ''
        if not re.fullmatch(r'sha256:[a-fA-F0-9]{64}', digest):
            raise RuntimeError('上游沒有提供 SHA-256 校驗碼，已停止安裝。請稍後重試。')
        h = hashlib.sha256()
        with self._open(asset['browser_download_url']) as response, target.open('wb') as output:
            total = int(response.headers.get('Content-Length', 0)) or int(asset.get('size', 0))
            received = 0
            while True:
                if self.stop.is_set():
                    raise RuntimeError('元件安裝已取消。')
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > 700 * 1024 * 1024:
                    raise RuntimeError('下載元件超過大小限制。')
                h.update(chunk)
                output.write(chunk)
                self._update(progress=round(received / total * 100, 1) if total else None)
        if h.hexdigest() != digest.split(':', 1)[1].lower():
            raise RuntimeError('元件校驗失敗，沒有安裝下載的檔案。')

    def _commit_files(self, sources):
        """Replace one component together; roll back if any executable is locked."""
        backups = {}
        installed = []
        try:
            for source in sources:
                target = self.tools_dir / source.name
                if target.exists():
                    backup = source.parent / (source.name + '.backup')
                    os.replace(target, backup)
                    backups[target] = backup
                os.replace(source, target)
                installed.append(target)
        except OSError:
            for target in reversed(installed):
                target.unlink(missing_ok=True)
            for target, backup in backups.items():
                os.replace(backup, target)
            raise
        else:
            for backup in backups.values():
                backup.unlink(missing_ok=True)

    def _install(self):
        staging = self.tools_dir / 'staging'
        staging.mkdir(exist_ok=True)
        try:
            manifest_path = self.tools_dir / 'versions.json'
            try:
                manifest = json.loads(manifest_path.read_text('utf-8'))
            except (OSError, ValueError):
                manifest = {}
            sources = [
                ('yt_dlp', 'yt-dlp/yt-dlp', lambda n: n == 'yt-dlp.exe', ['yt-dlp.exe']),
                ('ffmpeg', 'BtbN/FFmpeg-Builds', lambda n: bool(re.fullmatch(r'ffmpeg-.+-win64-gpl\.zip', n)), ['ffmpeg.exe', 'ffprobe.exe']),
                ('deno', 'denoland/deno', lambda n: n == 'deno-x86_64-pc-windows-msvc.zip', ['deno.exe']),
            ]
            for key, repo, match, executable_names in sources:
                self._update(message=f'正在下載 {"FFmpeg / FFprobe" if key == "ffmpeg" else "yt-dlp" if key == "yt_dlp" else "Deno"}…', progress=0)
                with self._open(f'https://api.github.com/repos/{repo}/releases/latest') as response:
                    release = json.load(response)
                asset = next((a for a in release['assets'] if match(a['name'])), None)
                if not asset:
                    raise RuntimeError(f'{repo} 尚未提供相容的 Windows 版本。')
                archive = staging / asset['name']
                self._download(asset, archive)
                notices = self.tools_dir / 'licenses' / key
                notices.mkdir(parents=True, exist_ok=True)
                if archive.suffix == '.zip':
                    with zipfile.ZipFile(archive) as bundle:
                        extracted = []
                        for executable in executable_names:
                            members = [i for i in bundle.infolist() if Path(i.filename).name == executable]
                            if len(members) != 1 or members[0].file_size > 700 * 1024 * 1024:
                                raise RuntimeError('元件壓縮檔內容不符合預期。')
                            destination = staging / executable
                            with bundle.open(members[0]) as source, destination.open('wb') as output:
                                shutil.copyfileobj(source, output)
                            extracted.append(destination)
                        self._commit_files(extracted)
                        for index, info in enumerate(bundle.infolist()):
                            basename = Path(info.filename).name
                            if not info.is_dir() and any(x in basename.lower() for x in ['license', 'copying', 'notice']) and info.file_size < 5 * 1024 * 1024:
                                (notices / f'{index}-{basename}').write_bytes(bundle.read(info))
                else:
                    self._commit_files([archive])
                archive.unlink(missing_ok=True)
                record = {'version': release['tag_name'], 'source': release['html_url'], 'download': asset['browser_download_url'], 'digest': asset['digest']}
                manifest[key] = record
                if key == 'ffmpeg':
                    manifest['ffprobe'] = record
                (notices / 'SOURCE.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
                temp = manifest_path.with_suffix('.tmp')
                temp.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
                os.replace(temp, manifest_path)
            self._update(message='下載元件已準備完成。', progress=100, error='')
        except Exception as exc:
            self._update(error=f'元件安裝失敗：{exc}', message='請檢查網路後重試。', progress=None)
        finally:
            self._update(running=False)

    def close(self):
        self.stop.set()
        if self.worker:
            self.worker.join(timeout=2)
