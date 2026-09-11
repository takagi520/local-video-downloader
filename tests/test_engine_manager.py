import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.engine_manager import EngineManager


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = EngineManager(Path(self.temp.name))

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def test_download_requires_valid_publisher_checksum(self):
        target = Path(self.temp.name)/'tool.exe'
        with self.assertRaises(RuntimeError):
            self.manager._download({'browser_download_url':'https://github.com/test/test'},target)
        payload = b'test executable bytes'
        response = io.BytesIO(payload)
        response.headers = {}
        asset = {'browser_download_url':'https://github.com/test/test','digest':'sha256:'+hashlib.sha256(payload).hexdigest()}
        with patch.object(self.manager,'_open',return_value=response):
            self.manager._download(asset,target)
        self.assertEqual(target.read_bytes(),payload)
        response = io.BytesIO(b'different bytes')
        response.headers = {}
        with patch.object(self.manager,'_open',return_value=response),self.assertRaises(RuntimeError):
            self.manager._download(asset,target)

    def test_unexpected_download_origin_is_rejected(self):
        with self.assertRaises(ValueError):
            self.manager._open('https://example.com/tool.exe')

    def test_component_update_restores_previous_files_when_replacement_fails(self):
        staging = Path(self.temp.name)/'staging'
        staging.mkdir()
        first = staging/'ffmpeg.exe'
        first.write_bytes(b'new')
        target = self.manager.tools_dir/'ffmpeg.exe'
        target.write_bytes(b'old')
        with self.assertRaises(FileNotFoundError):
            self.manager._commit_files([first,staging/'missing.exe'])
        self.assertEqual(target.read_bytes(),b'old')


if __name__ == '__main__':
    unittest.main()
