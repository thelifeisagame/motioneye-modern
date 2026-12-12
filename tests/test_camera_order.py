import json
import os
import tempfile
from unittest import TestCase
from unittest.mock import patch

from motioneye import config, settings
from motioneye.handlers.config import ConfigHandler
from tests.test_handlers import HandlerTestCase


class CameraOrderConfigTest(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._orig_conf_path = settings.CONF_PATH
        settings.CONF_PATH = self.temp_dir.name
        config.invalidate()

        # Create minimal motion.conf and three camera configs
        motion_conf = os.path.join(self.temp_dir.name, 'motion.conf')
        with open(motion_conf, 'w') as f:
            f.write('# @enabled on\n')
            f.write('camera camera-1.conf\n')
            f.write('camera camera-2.conf\n')
            f.write('camera camera-3.conf\n')
        os.chmod(motion_conf, 0o600)

        for cid in (1, 2, 3):
            cam_conf = os.path.join(self.temp_dir.name, f'camera-{cid}.conf')
            with open(cam_conf, 'w') as f:
                f.write(f'# @id {cid}\n')
                f.write('# @enabled on\n')
                f.write(f'camera_name Camera {cid}\n')
                f.write('netcam_url http://localhost/stream\n')
            os.chmod(cam_conf, 0o600)

    def tearDown(self):
        config.invalidate()
        settings.CONF_PATH = self._orig_conf_path
        self.temp_dir.cleanup()

    def test_default_order_is_ascending(self):
        self.assertEqual([1, 2, 3], config.get_camera_ids())
        self.assertEqual([], config.get_camera_order())

    def test_set_and_persist_camera_order(self):
        saved = config.set_camera_order([3, 1, 2])
        self.assertEqual([3, 1, 2], saved)
        self.assertEqual([3, 1, 2], config.get_camera_ids())

        # Verify order survives full cache invalidation (read from motion.conf)
        config.invalidate()
        self.assertEqual([3, 1, 2], config.get_camera_order())
        self.assertEqual([3, 1, 2], config.get_camera_ids())

    def test_set_camera_order_normalizes_invalid_and_missing_ids(self):
        saved = config.set_camera_order([2, 99, True, 'bad', 2, '3'])
        self.assertEqual([2, 3, 1], saved)
        self.assertEqual([2, 3, 1], config.get_camera_ids())

    def test_rem_camera_prunes_camera_order(self):
        config.set_camera_order([3, 2, 1])
        config.rem_camera(2)
        config.invalidate()
        self.assertEqual([3, 1], config.get_camera_order())
        self.assertEqual([3, 1], config.get_camera_ids())

    def test_add_camera_disables_motion_detection_by_default(self):
        with (
            patch('builtins._', side_effect=lambda s: s, create=True),
            patch('motioneye.motionctl.is_motion_pre42', return_value=False),
            patch('motioneye.motionctl.is_motion_post43', return_value=True),
            patch('motioneye.settings.MEDIA_PATH', self.temp_dir.name),
        ):
            cam = config.add_camera(
                {
                    'proto': 'netcam',
                    'scheme': 'http',
                    'host': '192.168.1.50',
                    'port': '80',
                    'path': '/stream',
                    'url': 'http://192.168.1.50/stream',
                    'username': '',
                    'password': '',
                    'name': 'Entree',
                }
            )
        self.assertFalse(cam['@motion_detection'])
        self.assertTrue(cam['pause'])
        self.assertEqual(15, cam['framerate'])
        self.assertEqual(15, cam['stream_maxrate'])


class CameraOrderHandlerTest(HandlerTestCase):
    handler_cls = ConfigHandler

    def test_reorder_requires_admin(self):
        response = self.fetch(
            '/config/reorder/',
            method='POST',
            body=json.dumps({'camera_order': [2, 1]}),
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(403, response.code)

    def test_reorder_validates_payload(self):
        cookie = self.make_session_cookie('admin')
        response = self.fetch(
            '/config/reorder/',
            method='POST',
            body=json.dumps({'camera_order': 'not-a-list'}),
            headers={'Cookie': cookie, 'Content-Type': 'application/json'},
        )
        self.assertEqual(400, response.code)

    def test_reorder_saves_order_for_admin(self):
        cookie = self.make_session_cookie('admin')
        with patch(
            'motioneye.config.set_camera_order', return_value=[3, 1, 2]
        ) as mock_set:
            response = self.fetch(
                '/config/reorder/',
                method='POST',
                body=json.dumps({'camera_order': [3, 1, 2]}),
                headers={'Cookie': cookie, 'Content-Type': 'application/json'},
            )
        self.assertEqual(200, response.code)
        self.assertEqual({'camera_order': [3, 1, 2]}, json.loads(response.body))
        mock_set.assert_called_once_with([3, 1, 2])
