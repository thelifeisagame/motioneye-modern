import json
import os
import tempfile
from unittest import TestCase
from unittest.mock import AsyncMock, MagicMock, patch

from motioneye import config, settings
from motioneye.handlers.webrtc import WebRtcHandler
from tests.test_handlers import _FAKE_CAMERA_CONFIG, HandlerTestCase


class Go2RtcConfigTest(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._orig_conf_path = settings.CONF_PATH
        settings.CONF_PATH = self.temp_dir.name
        config.invalidate()

        motion_conf = os.path.join(self.temp_dir.name, 'motion.conf')
        with open(motion_conf, 'w') as f:
            f.write('# @enabled on\n')
            f.write('# @admin_username admin\n')
            f.write('# @normal_username user\n')
            f.write('# @lang en\n')
        os.chmod(motion_conf, 0o600)

    def tearDown(self):
        config.invalidate()
        settings.CONF_PATH = self._orig_conf_path
        self.temp_dir.cleanup()

    def test_main_go2rtc_url_round_trip(self):
        main_dict = config.main_ui_to_dict(
            {
                'admin_username': 'admin',
                'normal_username': 'user',
                'lang': 'fr',
                'go2rtc_url': '192.168.1.50:1984/',
                'go2rtc_mode': 'proxy',
            }
        )
        self.assertEqual('http://192.168.1.50:1984', main_dict['@go2rtc_url'])
        self.assertEqual('proxy', main_dict['@go2rtc_mode'])

        config.set_main(main_dict)
        config.invalidate()

        self.assertEqual('http://192.168.1.50:1984', config.get_go2rtc_url())
        self.assertEqual('proxy', config.get_go2rtc_mode())
        ui = config.main_dict_to_ui(config.get_main())
        self.assertEqual('http://192.168.1.50:1984', ui['go2rtc_url'])
        self.assertEqual('proxy', ui['go2rtc_mode'])

    def test_simple_mjpeg_go2rtc_fields(self):
        prev = {
            '@id': 1,
            '@url': 'http://cam/mjpg',
            '@enabled': True,
            'camera_name': 'Front',
        }
        updated = config.simple_mjpeg_camera_ui_to_dict(
            {
                'name': 'Front',
                'enabled': True,
                'go2rtc_enabled': True,
                'go2rtc_stream': 'front_hd',
            },
            prev,
        )
        self.assertTrue(updated['@go2rtc_enabled'])
        self.assertEqual('front_hd', updated['@go2rtc_stream'])

        ui = config.simple_mjpeg_camera_dict_to_ui(updated)
        self.assertTrue(ui['go2rtc_enabled'])
        self.assertEqual('front_hd', ui['go2rtc_stream'])


class WebRtcHandlerTest(HandlerTestCase):
    handler_cls = WebRtcHandler

    def setUp(self):
        super().setUp()
        self._orig_admin_only = _FAKE_CAMERA_CONFIG.get('@admin_only', False)
        self._orig_go2rtc_enabled = _FAKE_CAMERA_CONFIG.get('@go2rtc_enabled')
        self._orig_go2rtc_stream = _FAKE_CAMERA_CONFIG.get('@go2rtc_stream')

    def tearDown(self):
        _FAKE_CAMERA_CONFIG['@admin_only'] = self._orig_admin_only
        if self._orig_go2rtc_enabled is None:
            _FAKE_CAMERA_CONFIG.pop('@go2rtc_enabled', None)
        else:
            _FAKE_CAMERA_CONFIG['@go2rtc_enabled'] = self._orig_go2rtc_enabled
        if self._orig_go2rtc_stream is None:
            _FAKE_CAMERA_CONFIG.pop('@go2rtc_stream', None)
        else:
            _FAKE_CAMERA_CONFIG['@go2rtc_stream'] = self._orig_go2rtc_stream
        super().tearDown()

    def test_list_streams_requires_admin(self):
        response = self.fetch('/webrtc/streams/')
        self.assertEqual(403, response.code)

    def test_list_streams_rejects_invalid_url(self):
        cookie = self.make_session_cookie('admin')
        response = self.fetch(
            '/webrtc/streams/?url=file:///etc/passwd',
            headers={'Cookie': cookie},
        )
        self.assertEqual(400, response.code)

    def test_list_streams_proxies_go2rtc_response(self):
        cookie = self.make_session_cookie('admin')
        fake_resp = MagicMock()
        fake_resp.error = None
        fake_resp.code = 200
        fake_resp.body = json.dumps({'jardin': {}, 'entree': {}}).encode('utf-8')

        mock_client = MagicMock()
        mock_client.fetch = AsyncMock(return_value=fake_resp)

        with (
            patch(
                'motioneye.config.get_go2rtc_url',
                return_value='http://192.168.1.10:1984',
            ),
            patch(
                'motioneye.handlers.webrtc.AsyncHTTPClient', return_value=mock_client
            ),
        ):
            response = self.fetch('/webrtc/streams/', headers={'Cookie': cookie})

        self.assertEqual(200, response.code)
        body = json.loads(response.body)
        self.assertEqual(['entree', 'jardin'], body['streams'])
        self.assertEqual(2, body['count'])

    def test_offer_requires_authentication(self):
        response = self.fetch(
            '/webrtc/1/offer/',
            method='POST',
            body=json.dumps({'type': 'offer', 'sdp': 'v=0\r\n'}),
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(403, response.code)

    def test_offer_denied_for_admin_only_camera(self):
        _FAKE_CAMERA_CONFIG['@admin_only'] = True
        _FAKE_CAMERA_CONFIG['@go2rtc_enabled'] = True
        _FAKE_CAMERA_CONFIG['@go2rtc_stream'] = 'entree'
        cookie = self.make_session_cookie('normal')

        response = self.fetch(
            '/webrtc/1/offer/',
            method='POST',
            body=json.dumps({'type': 'offer', 'sdp': 'v=0\r\n'}),
            headers={'Cookie': cookie, 'Content-Type': 'application/json'},
        )
        self.assertEqual(403, response.code)
        self.assertIn('admin-only', json.loads(response.body).get('error', ''))

    def test_offer_requires_go2rtc_enabled(self):
        _FAKE_CAMERA_CONFIG['@go2rtc_enabled'] = False
        _FAKE_CAMERA_CONFIG['@go2rtc_stream'] = 'entree'
        cookie = self.make_session_cookie('normal')

        with patch(
            'motioneye.config.get_go2rtc_url', return_value='http://192.168.1.10:1984'
        ):
            response = self.fetch(
                '/webrtc/1/offer/',
                method='POST',
                body=json.dumps({'type': 'offer', 'sdp': 'v=0\r\n'}),
                headers={'Cookie': cookie, 'Content-Type': 'application/json'},
            )
        self.assertEqual(400, response.code)

    def test_offer_proxies_sdp_and_returns_answer(self):
        _FAKE_CAMERA_CONFIG['@admin_only'] = False
        _FAKE_CAMERA_CONFIG['@go2rtc_enabled'] = True
        _FAKE_CAMERA_CONFIG['@go2rtc_stream'] = 'entree'
        cookie = self.make_session_cookie('normal')

        fake_resp = MagicMock()
        fake_resp.error = None
        fake_resp.code = 201
        fake_resp.headers = {'Content-Type': 'application/sdp'}
        fake_resp.body = b'v=0\r\no=- 123 2 IN IP4 127.0.0.1\r\n'

        mock_client = MagicMock()
        mock_client.fetch = AsyncMock(return_value=fake_resp)

        with (
            patch(
                'motioneye.config.get_go2rtc_url',
                return_value='http://192.168.1.10:1984',
            ),
            patch(
                'motioneye.handlers.webrtc.AsyncHTTPClient', return_value=mock_client
            ),
        ):
            response = self.fetch(
                '/webrtc/1/offer/',
                method='POST',
                body=json.dumps(
                    {'type': 'offer', 'sdp': 'v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\n'}
                ),
                headers={'Cookie': cookie, 'Content-Type': 'application/json'},
            )

        self.assertEqual(200, response.code)
        body = json.loads(response.body)
        self.assertEqual('answer', body['type'])
        self.assertIn('v=0', body['sdp'])

        called_req = mock_client.fetch.call_args[0][0]
        self.assertEqual(
            'http://192.168.1.10:1984/api/webrtc?src=entree', called_req.url
        )
        self.assertEqual('POST', called_req.method)
        self.assertEqual('application/sdp', called_req.headers['Content-Type'])

    def test_stream_proxy_requires_authentication(self):
        response = self.fetch('/webrtc/1/stream/')
        self.assertEqual(403, response.code)

    def test_stream_proxy_relays_mp4_bytes(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        received_paths = []

        class FakeGo2Rtc(BaseHTTPRequestHandler):
            def do_GET(self):
                received_paths.append(self.path)
                self.send_response(200)
                self.send_header('Content-Type', 'video/mp4')
                self.end_headers()
                self.wfile.write(b'\x00\x00\x00\x18ftypmp42FAKE_MP4_DATA')

            def log_message(self, format, *args):
                pass

        server = HTTPServer(('127.0.0.1', 0), FakeGo2Rtc)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        try:
            _FAKE_CAMERA_CONFIG['@admin_only'] = False
            _FAKE_CAMERA_CONFIG['@go2rtc_enabled'] = True
            _FAKE_CAMERA_CONFIG['@go2rtc_stream'] = 'entree'
            cookie = self.make_session_cookie('normal')

            with patch(
                'motioneye.config.get_go2rtc_url',
                return_value=f'http://127.0.0.1:{port}',
            ):
                response = self.fetch('/webrtc/1/stream/', headers={'Cookie': cookie})

            self.assertEqual(200, response.code)
            self.assertEqual('video/mp4', response.headers.get('Content-Type'))
            self.assertEqual('no', response.headers.get('X-Accel-Buffering'))
            self.assertEqual(b'\x00\x00\x00\x18ftypmp42FAKE_MP4_DATA', response.body)
            self.assertEqual(['/api/stream.mp4?src=entree'], received_paths)
        finally:
            server.shutdown()
            server.server_close()
