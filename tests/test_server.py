"""Exercise local authentication, request validation and the application API."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from app.server import InstanceGuard, LocalApp, make_server


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = LocalApp(Path(self.temp.name))
        self.server = make_server(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.app.close()
        self.thread.join(3)
        self.temp.cleanup()

    def request(self, method, path, data=None, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        values = {'X-App-Token': self.app.token, 'Content-Type':'application/json'}
        values.update(headers or {})
        connection.request(method,path,body=json.dumps(data) if data is not None else None,headers=values)
        response = connection.getresponse()
        content = response.read()
        result = response.status, content, dict(response.getheaders())
        connection.close()
        return result

    def test_state_requires_token_and_rejects_cross_site_or_rebound_host(self):
        self.assertEqual(self.request('GET','/api/state',headers={'X-App-Token':''})[0],401)
        self.assertEqual(self.request('GET','/api/state',headers={'Origin':'https://example.com'})[0],403)
        self.assertEqual(self.request('GET','/api/state',headers={'Host':'example.com'})[0],403)
        status,content,headers = self.request('GET','/api/state')
        self.assertEqual(status,200)
        self.assertIn('jobs',json.loads(content))
        self.assertEqual(headers['Cache-Control'],'no-store')

    def test_static_allowlist_does_not_expose_runtime_or_source_files(self):
        for path in ['/../main.py','/state.json','/api/../app/server.py','/favicon.svg/..']:
            self.assertEqual(self.request('GET',path)[0],404)
        status,content,headers = self.request('GET','/')
        self.assertEqual(status,200)
        self.assertNotIn(self.app.token.encode(),content)
        self.assertEqual(headers['X-Frame-Options'],'DENY')

    def test_settings_validation_and_history_clear(self):
        self.assertEqual(self.request('POST','/api/settings',{'concurrent_downloads':0})[0],400)
        self.assertEqual(self.request('POST','/api/settings',{'concurrent_downloads':3})[0],200)
        self.assertEqual(self.app.snapshot()['settings']['concurrent_downloads'],3)
        self.assertEqual(self.request('POST','/api/jobs/clear',{})[0],200)
        self.assertEqual(self.request('POST','/api/jobs/missing/retry',{})[0],404)

    def test_no_download_without_ready_tools_or_during_update(self):
        with patch.object(self.app.engines,'snapshot',return_value={'ready':False,'running':False}):
            self.assertEqual(self.request('POST','/api/jobs',{'urls':['https://example.com/video']})[0],409)
        with patch.object(self.app.engines,'snapshot',return_value={'ready':True,'running':True}):
            self.assertEqual(self.request('POST','/api/jobs',{'urls':['https://example.com/video']})[0],409)

    def test_post_rejects_non_json_content_type(self):
        self.assertEqual(self.request('POST','/api/settings',{},headers={'Content-Type':'text/plain'})[0],400)

    def test_second_instance_detects_lock_without_reading_locked_bytes(self):
        first = InstanceGuard(Path(self.temp.name))
        second = None
        try:
            self.assertTrue(first.acquired)
            second = InstanceGuard(Path(self.temp.name))
            self.assertFalse(second.acquired)
        finally:
            if second:
                second.close()
            first.close()


if __name__ == '__main__':
    unittest.main()
