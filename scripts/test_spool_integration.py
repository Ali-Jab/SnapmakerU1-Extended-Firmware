# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from pathlib import Path

import jinja2
import yaml

overlay = Path(__file__).resolve().parents[1] / 'overlays/firmware-extended'
share = Path('root/usr/local/share')


class Integration(unittest.TestCase):
    def test_internal_player(self):
        path = overlay / '60-app-camera' / share / 'firmware-config/functions/15_settings_camera.yaml'
        links = yaml.safe_load(path.read_text(encoding='utf8'))['links']
        camera = links['internal-camera']
        self.assertEqual(camera['url'], '/webcam/webrtc')
        self.assertEqual(camera['label'], 'WebRTC Player')
        self.assertEqual(camera['condition'], {'setting': 'camera-internal', 'value': 'paxx12'})
        self.assertEqual(links['usb-camera']['url'], '/webcam2/')

    def test_queued_tagless_assignment(self):
        cfg = (overlay / '38-feature-spoollink' / share / 'spoollink/klipper.cfg').read_text()
        template = jinja2.Environment(variable_start_string='{', variable_end_string='}',
                                      undefined=jinja2.StrictUndefined).from_string(cfg.split('gcode:\n')[1])
        calls = []

        def abort(message):
            raise ValueError(message)

        def render(uid, **params):
            return template.render(params=dict(CHANNEL=1, SPOOL_ID=60, **params),
                                   printer={'filament_detect': {'info': [{}, {'CARD_UID': uid}]}},
                                   action_raise_error=abort,
                                   action_call_remote_method=lambda method, **fields: calls.append(fields))

        render(0, EXPECT_UNTAGGED=1)
        with self.assertRaisesRegex(ValueError, 'RFID changed'):
            render([1, 2], EXPECT_UNTAGGED=1)
        render([1, 2])
        self.assertEqual([call['card_uid'] for call in calls], ['', '0102'])
