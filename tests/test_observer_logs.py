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
        accesslog.reset_visit_cooldown()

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

    def test_already_logged_in_observer_visit_is_recorded_and_deduped(self):
        import gettext

        orig_trad = settings.traduction
        settings.traduction = gettext.NullTranslations()
        try:
            normal_cookie = self.make_session_cookie('normal')
            admin_cookie = self.make_session_cookie('admin')

            # Admin visiting / should NOT be logged
            r_admin = self.fetch('/', headers={'Cookie': admin_cookie})
            self.assertEqual(200, r_admin.code)
            self.assertEqual(0, len(accesslog.read_observer_logs()))

            # Observer visiting / SHOULD be logged as 'visit'
            r_obs1 = self.fetch(
                '/',
                headers={
                    'Cookie': normal_cookie,
                    'User-Agent': 'Mozilla/5.0 (Linux; Android 14) Chrome/130.0.0.0 Mobile',
                    'CF-Connecting-IP': '91.160.12.34',
                },
            )
            self.assertEqual(200, r_obs1.code)

            # Immediate duplicate within cooldown should be deduped
            r_obs2 = self.fetch(
                '/',
                headers={
                    'Cookie': normal_cookie,
                    'User-Agent': 'Mozilla/5.0 (Linux; Android 14) Chrome/130.0.0.0 Mobile',
                    'CF-Connecting-IP': '91.160.12.34',
                },
            )
            self.assertEqual(200, r_obs2.code)

            entries = accesslog.read_observer_logs()
            self.assertEqual(1, len(entries))
            self.assertEqual('visit', entries[0]['status'])
            self.assertEqual('viewer', entries[0]['username'])
            self.assertEqual('91.160.12.34', entries[0]['ip'])
            self.assertEqual('Chrome / Android', entries[0]['device'])
        finally:
            settings.traduction = orig_trad

    @staticmethod
    def _parse_set_cookies(response) -> dict[str, str]:
        from http.cookies import SimpleCookie

        parsed: dict[str, str] = {}
        for header in response.headers.get_list('Set-Cookie'):
            c = SimpleCookie()
            c.load(header)
            for k, v in c.items():
                parsed[k] = v.value
        return parsed

    def test_multi_instance_session_cookies_are_isolated_by_host_port(self):
        r1 = self.fetch(
            '/login/',
            method='POST',
            body=json.dumps({'username': 'admin', 'password': 'adminpass'}),
            headers={
                'Content-Type': 'application/json',
                'Host': '192.168.1.10:8765',
            },
        )
        r2 = self.fetch(
            '/login/',
            method='POST',
            body=json.dumps({'username': 'admin', 'password': 'adminpass'}),
            headers={
                'Content-Type': 'application/json',
                'Host': '192.168.1.10:8766',
            },
        )
        self.assertEqual(200, r1.code)
        self.assertEqual(200, r2.code)

        c1 = self._parse_set_cookies(r1)
        c2 = self._parse_set_cookies(r2)

        # Standard 'user' cookie is also returned for API clients like Home Assistant
        self.assertIn('user', c1)
        self.assertIn('user', c2)

        scoped1 = [k for k in c1 if k.startswith('user_')]
        scoped2 = [k for k in c2 if k.startswith('user_')]
        self.assertEqual(1, len(scoped1))
        self.assertEqual(1, len(scoped2))
        name1 = scoped1[0]
        name2 = scoped2[0]
        self.assertNotEqual(name1, name2)

        # Sending both scoped cookies + overwritten 'user' cookie authenticates :8765
        both = (
            f'{name1}={c1[name1]}; {name2}={c2[name2]}; user={c2["user"]}'
        )
        check1 = self.fetch(
            '/login/',
            headers={'Cookie': both, 'Host': '192.168.1.10:8765'},
        )
        self.assertEqual(200, check1.code)

        # Logging out of :8765 clears name1 and leaves name2 + :8766's user cookie untouched
        logout1 = self.fetch(
            '/logout/',
            method='POST',
            body='',
            headers={'Cookie': both, 'Host': '192.168.1.10:8765'},
        )
        self.assertEqual(200, logout1.code)
        cleared_names = set(self._parse_set_cookies(logout1).keys())
        self.assertIn(name1, cleared_names)
        self.assertNotIn(name2, cleared_names)
        self.assertNotIn('user', cleared_names)

    def test_home_assistant_client_standard_user_cookie_and_null_password(self):
        # API clients such as Home Assistant's motioneye-client only read/send
        # the standard 'user' cookie.
        r = self.fetch(
            '/login',
            method='POST',
            body=json.dumps({'username': 'admin', 'password': 'adminpass'}),
            headers={
                'Content-Type': 'application/json',
                'Host': '192.168.1.103:8765',
            },
        )
        self.assertEqual(200, r.code)
        cookies = self._parse_set_cookies(r)
        self.assertIn('user', cookies)

        # Authenticating with only the 'user' cookie works
        check = self.fetch(
            '/login',
            headers={
                'Cookie': f'user={cookies["user"]}',
                'Host': '192.168.1.103:8765',
            },
        )
        self.assertEqual(200, check.code)

        # Logging out with only the 'user' cookie clears 'user' too
        logout = self.fetch(
            '/logout',
            method='POST',
            body='',
            headers={
                'Cookie': f'user={cookies["user"]}',
                'Host': '192.168.1.103:8765',
            },
        )
        self.assertEqual(200, logout.code)
        self.assertIn('user', self._parse_set_cookies(logout))

        # JSON null password should be treated as empty string, not fail as invalid
        empty_pass_config = {
            '@admin_username': 'admin',
            '@admin_password': '',
            '@normal_username': 'user',
            '@normal_password': '',
            '@client_secret': 'test-client-secret-1234',
        }
        with patch.object(config, '_main_config_cache', empty_pass_config):
            r_null = self.fetch(
                '/login',
                method='POST',
                body=json.dumps({'username': 'admin', 'password': None}),
                headers={'Content-Type': 'application/json'},
            )
        self.assertEqual(200, r_null.code)
