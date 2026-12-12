import json
import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from tornado.httputil import HTTPHeaders, HTTPServerRequest

from motioneye import config, settings
from motioneye.handlers.accesslog import ObserverLogHandler
from motioneye.handlers.login import _failed_logins
from motioneye.utils import accesslog
from tests.test_handlers import HandlerTestCase


class AccessLogUnitTest(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._orig_conf_path = settings.CONF_PATH
        settings.CONF_PATH = self.temp_dir.name

    def tearDown(self):
        settings.CONF_PATH = self._orig_conf_path
        self.temp_dir.cleanup()

    def test_record_read_and_clear_observer_logs(self):
        req = HTTPServerRequest(
            method='POST',
            uri='/login/',
            headers=HTTPHeaders(
                {
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0.0.0 Safari/537.36',
                    'X-Forwarded-For': '82.123.45.67, 172.17.0.1',
                    'Accept-Language': 'fr-FR,fr;q=0.9',
                }
            ),
        )
        req.remote_ip = '172.17.0.1'

        entry = accesslog.record_observer_login(
            req, username='user', status='success', remember=True
        )
        self.assertIsNotNone(entry)
        self.assertEqual('82.123.45.67', entry['ip'])
        self.assertEqual('172.17.0.1', entry['proxy_ip'])
        self.assertEqual('Chrome / Windows', entry['device'])
        self.assertEqual('fr-FR', entry['language'])
        self.assertEqual('success', entry['status'])

        entries = accesslog.read_observer_logs()
        self.assertEqual(1, len(entries))
        self.assertEqual('user', entries[0]['username'])

        accesslog.clear_observer_logs()
        self.assertEqual([], accesslog.read_observer_logs())


class ObserverLogHandlerTest(HandlerTestCase):
    handler_cls = ObserverLogHandler

    def setUp(self):
        super().setUp()
        self.temp_dir = tempfile.TemporaryDirectory()
        self._orig_conf_path = settings.CONF_PATH
        settings.CONF_PATH = self.temp_dir.name
        config.invalidate()
        _failed_logins.clear()

        motion_conf = os.path.join(self.temp_dir.name, 'motion.conf')
        with open(motion_conf, 'w') as f:
            f.write('# @enabled on\n')
            f.write('# @admin_username admin\n')
            f.write('# @admin_password adminpass\n')
            f.write('# @normal_username viewer\n')
            f.write('# @normal_password viewerpass\n')
        os.chmod(motion_conf, 0o600)

    def tearDown(self):
        _failed_logins.clear()
        config.invalidate()
        settings.CONF_PATH = self._orig_conf_path
        self.temp_dir.cleanup()
        super().tearDown()

    def test_observer_cannot_view_or_clear_logs(self):
        normal_cookie = self.make_session_cookie('normal')

        resp_get = self.fetch('/logs/observer/', headers={'Cookie': normal_cookie})
        self.assertEqual(403, resp_get.code)

        resp_post = self.fetch(
            '/logs/observer/',
            method='POST',
            body=json.dumps({'action': 'clear'}),
            headers={'Cookie': normal_cookie, 'Content-Type': 'application/json'},
        )
        self.assertEqual(403, resp_post.code)

    def test_unauthenticated_cannot_view_logs(self):
        resp = self.fetch('/logs/observer/')
        self.assertEqual(403, resp.code)

    def test_login_records_observer_only_and_admin_can_read_and_clear(self):
        # 1. Failed observer login
        resp_fail = self.fetch(
            '/login/',
            method='POST',
            body=json.dumps({'username': 'viewer', 'password': 'wrong'}),
            headers={
                'Content-Type': 'application/json',
                'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1',
            },
        )
        self.assertEqual(401, resp_fail.code)

        # 2. Successful observer login
        resp_ok = self.fetch(
            '/login/',
            method='POST',
            body=json.dumps({'username': 'viewer', 'password': 'viewerpass'}),
            headers={
                'Content-Type': 'application/json',
                'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:131.0) Firefox/131.0',
                'X-Real-IP': '192.168.1.99',
            },
        )
        self.assertEqual(200, resp_ok.code)

        # 3. Admin login should NOT be recorded in observer logs
        resp_admin = self.fetch(
            '/login/',
            method='POST',
            body=json.dumps({'username': 'admin', 'password': 'adminpass'}),
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(200, resp_admin.code)

        # 4. Admin fetches observer logs (newest first)
        admin_cookie = self.make_session_cookie('admin')
        logs_resp = self.fetch('/logs/observer/', headers={'Cookie': admin_cookie})
        self.assertEqual(200, logs_resp.code)
        data = json.loads(logs_resp.body)
        self.assertEqual(2, data['count'])
        self.assertEqual('success', data['entries'][0]['status'])
        self.assertEqual('192.168.1.99', data['entries'][0]['ip'])
        self.assertEqual('Firefox / Linux', data['entries'][0]['device'])
        self.assertEqual('failed', data['entries'][1]['status'])
        self.assertEqual('Safari / iPhone', data['entries'][1]['device'])

        # 5. Admin clears logs
        clear_resp = self.fetch(
            '/logs/observer/',
            method='POST',
            body=json.dumps({'action': 'clear'}),
            headers={'Cookie': admin_cookie, 'Content-Type': 'application/json'},
        )
        self.assertEqual(200, clear_resp.code)
        after_resp = self.fetch('/logs/observer/', headers={'Cookie': admin_cookie})
        self.assertEqual(0, json.loads(after_resp.body)['count'])
