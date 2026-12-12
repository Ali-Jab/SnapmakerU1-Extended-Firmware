#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the packaged Klipper handlers against simulated transport and sensors."""
import ast
import copy
import logging
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj

extras = Path(sys.argv.pop(1)) / 'home/lava/klipper/klippy/extras'
protocol = ast.parse((extras / 'filament_protocol.py').read_text())
defaults = ast.literal_eval(next(node.value for node in protocol.body
                                 if isinstance(node, ast.Assign) and node.targets[0].id == 'FILAMENT_INFO_STRUCT'))


def handlers(module, names):
    tree = ast.parse((extras / (module + '.py')).read_text())
    methods = [node for node in ast.walk(tree)
               if isinstance(node, ast.FunctionDef) and node.name in names]
    assert len(methods) == len(names)
    scope = dict(copy=copy, logging=logging, filament_protocol=Obj(FILAMENT_INFO_STRUCT=defaults),
                 PHYSICAL_EXTRUDER_NUM=4, FILAMENT_COLOR_NUMS_MAX=5, FILAMENT_DT_STATE_IDLE=0,
                 FILAMENT_DT_STATE_DETECTING=1, DEFAULT_PRINT_TASK_CONFIG={})
    exec(compile(ast.Module(body=methods, type_ignores=[]), module, 'exec'), scope)
    return type(module, (), {m.name: scope[m.name] for m in methods})


Detector = handlers('filament_detect', ['_handle_filament_detect_set', '_filament_info_update',
                                        'request_clear_filament_info', 'request_update_filament_info',
                                        '_runout_evt_handle'])
Config = handlers('print_task_config', ['_rfid_filament_info_update_cb', 'cmd_SET_PRINT_FILAMENT_CONFIG'])


class Spools(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg = Config()
        self.fd = fd = Detector()
        data = {key: [None] * 4 for key in (
            'filament_vendor', 'filament_type', 'filament_sub_type', 'filament_color',
            'filament_color_rgba', 'filament_color_multi', 'filament_official',
            'filament_sku', 'filament_spool_id', 'filament_soft')}
        data['filament_spool_id'] = [59, 0, 0, 0]
        cfg.print_task_config = data
        cfg.printer = fd.printer = Obj(lookup_object=lambda *a: cfg,
                                       update_snapmaker_config_file=lambda *a: True)
        cfg.config_path = None
        cfg.filament_param_obj = None
        cfg.gcode = Obj(run_script_from_command=lambda script: None)
        cfg.backup_filament_info = lambda i: None
        cfg.update_filament_edit_flag = lambda: None
        fd._channel_nums = 4
        fd._state = [0] * 4
        fd._filament_info = [dict(defaults) for _ in range(4)]
        fd._fm175xx_reader = None
        fd._notify_data_update_cb = [cfg._rfid_filament_info_update_cb]
        fd.filament_feed_objects = []
        fd.reactor = Obj(monotonic=lambda: 1.0, register_async_callback=lambda cb: cb(1.0))
        cfg._rfid_filament_info_update_cb(1, dict(defaults, SPOOL_ID=60, OFFICIAL=True,
            VENDOR='eSun', MAIN_TYPE='PLA+', SUB_TYPE='', RGB_1=0xEF7AA4), True)

    def scan(self, **params):
        self.fd._handle_filament_detect_set(Obj(
            get_int=lambda k, d: 1, get_dict=lambda k, d: params,
            send=lambda reply: self.assertEqual(reply, {'state': 'success'}),
            error=ValueError, set_error=lambda e: self.fail(str(e))))

    def ids(self, second):
        self.assertEqual(self.cfg.print_task_config['filament_spool_id'], [59, second, 0, 0])

    def edit(self, **kwargs):
        params = dict(CONFIG_EXTRUDER=1, FORCE=1, **kwargs)
        self.cfg.cmd_SET_PRINT_FILAMENT_CONFIG(Obj(get=params.get, error=ValueError,
            get_int=lambda k, d=None, **opts: params.get(k, d), get_raw_command_parameters=lambda: 'test'))

    def test_load_no_tag_then_removal(self):
        self.fd._runout_evt_handle(1, True)
        self.assertEqual(self.fd._state[1], 1)
        self.scan()
        self.scan()
        self.ids(60)
        self.assertEqual(self.fd._state[1], 0)
        self.assertEqual(self.cfg.print_task_config['filament_type'][1], 'PLA+')
        self.fd._runout_evt_handle(1, False)
        self.ids(0)

    def test_tag_missed_then_explicit_reset(self):
        self.fd._filament_info[1]['CARD_UID'] = [1, 2, 3, 4]
        self.scan()
        self.ids(60)
        self.fd.request_clear_filament_info(1)
        self.ids(0)

    def test_same_uid_only_then_new_uid(self):
        self.fd._filament_info[1]['CARD_UID'] = [1, 2, 3, 4]
        self.scan(CARD_UID=[1, 2, 3, 4])
        self.ids(60)
        self.scan(CARD_UID=[9, 8, 7, 6])
        self.ids(0)
        self.assertEqual(self.fd._filament_info[1]['CARD_UID'], [9, 8, 7, 6])

    def test_new_tag_after_user_edit(self):
        self.edit(FILAMENT_SPOOL_ID=60, EXPECTED_SPOOL_ID=60)
        self.scan(CARD_UID=[1, 2, 3, 4])
        self.ids(0)

    def test_full_data_replaces_slot(self):
        self.scan(VENDOR='Generic', MAIN_TYPE='PETG', CARD_UID=[3, 4, 5, 6])
        self.ids(0)
        self.assertEqual(self.cfg.print_task_config['filament_type'][1], 'PETG')

    def test_edit_and_deliberate_clear(self):
        self.edit(VENDOR='eSun', FILAMENT_TYPE='PLA+', FILAMENT_SUBTYPE='')
        self.ids(60)
        self.edit(FILAMENT_SPOOL_ID=60, EXPECTED_SPOOL_ID=60,
                  VENDOR='eSun', FILAMENT_TYPE='PLA', FILAMENT_SUBTYPE='')
        self.ids(60)
        self.assertEqual(self.cfg.print_task_config['filament_type'][1], 'PLA')
        self.edit(FILAMENT_SPOOL_ID=0)
        self.ids(0)

    def test_unconfirmed_material_change(self):
        with self.assertRaisesRegex(ValueError, 'Confirm'):
            self.edit(VENDOR='eSun', FILAMENT_TYPE='PLA', FILAMENT_SUBTYPE='')
        self.ids(60)
        self.assertEqual(self.cfg.print_task_config['filament_type'][1], 'PLA+')

    def test_stale_editor(self):
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.edit(FILAMENT_SPOOL_ID=61, EXPECTED_SPOOL_ID=61)
        self.ids(60)


if __name__ == '__main__':
    unittest.main()
