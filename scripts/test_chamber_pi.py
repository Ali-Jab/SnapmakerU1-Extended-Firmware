# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests. CHAMBER_ROOTFS selects the unpacked candidate for integration checks."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

OVERLAY = Path(__file__).resolve().parents[1] / 'overlays/firmware-extended/43-feature-chamber-pi'
ROOT = Path(os.environ.get('CHAMBER_ROOTFS', OVERLAY / 'root'))
EXTRAS = ROOT / 'home/lava/klipper/klippy/extras'


def module(name):
    spec = importlib.util.spec_from_file_location(name, EXTRAS / (name + '.py'))
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


class Control(unittest.TestCase):
    def test_window_freezes_output_and_integral_and_uses_nearest_edge(self):
        pi = module('chamber_pi').CoolingPI(.04, .002, .1, .4, window=.5)
        self.assertAlmostEqual(pi.step(1., 5.), .425)
        for _ in range(20):
            for error in (.5, 0., -.5):
                self.assertAlmostEqual(pi.step(error, 5.), .425)
                self.assertAlmostEqual(pi.integral, .405)
        self.assertAlmostEqual(pi.step(-1., 5.), .38)

    def test_response(self):
        # Integral bias starts at 60%. Five seconds at +1 C adds one point.
        pi = module('chamber_pi').CoolingPI(kp=.02, ki=.002, minimum=.2, bias=.6)
        self.assertAlmostEqual(pi.step(1., 5.), .63)
        self.assertAlmostEqual(pi.step(0., 5.), .61)
        self.assertAlmostEqual(pi.step(-1., 5.), .58)

    def test_limits_and_recovery(self):
        pi = module('chamber_pi').CoolingPI(kp=.1, ki=.01, minimum=.2, bias=.6)
        for error, bound in ((-8., .2), (8., 1.)):
            for i in range(200):
                previous = pi.speed
                output = pi.step(error, 5.)
                self.assertLessEqual(abs(output - previous), .050001)
            self.assertAlmostEqual(output, bound)
            # Reverse direction after saturation without unwinding 1000 s of error.
            self.assertAlmostEqual(pi.step(-error, 5.), bound + (.05 if error < 0 else -.05))


class Config(dict):
    error = ValueError

    def copy_with(self, **kwargs):
        config = Config(self)
        config.update(kwargs)
        config.printer = self.printer
        return config

    def get_printer(self):
        return self.printer

    def getfloat(self, key, default, **bounds):
        v = float(self.get(key, default))
        if v < bounds.get('minval', v) or v > bounds.get('maxval', v):
            raise self.error(key)
        return v

    def getboolean(self, key, default):
        return self.get(key, default)


class Policy(unittest.TestCase):
    def setUp(self):
        self.mod = module('chamber_pi')
        self.objects = {}
        self.events = {}
        self.messages = []
        self.commands = []
        self.config = Config(enabled=True, pla_kp=.02, pla_ki=.002, tpu_kp=.01, tpu_ki=.001)
        self.config.printer = NS(lookup_object=self.objects.get,
                                 register_event_handler=self.events.__setitem__)
        self.sensor = NS(last_temp=32., chamber_sample_time=100.)
        self.fan = NS(last_fan_value=.6, max_power=1.)
        self.cover = NS(printer=self.config.printer, external_temp_sensor=self.sensor,
                        average_temperature=32., critical_chamber_temp=48.,
                        critical_temp_reported=False, desired_chamber_temp=42.,
                        dynamic_fan_control=True, _power_detected=True,
                        print_stats=NS(state='printing'), purifier_mode=1,
                        _exhaust_fan=NS(fan=self.fan),
                        set_exhaust_fan_speed=self.write, gcode=NS(respond_info=self.messages.append))
        self.bed = (70., 70.)
        self.objects['heater_bed'] = NS(heater=NS(get_temp=lambda now: self.bed))
        self.pi = self.mod.load_config(self.config)

    def write(self, value):
        self.commands.append(value)
        self.fan.last_fan_value = value

    def start(self, profile='PLA', **kwargs):
        self.pi.start(self.cover, dict(PI_PROFILE=profile, **kwargs))

    def tick(self, t, temp):
        self.sensor.last_temp = self.cover.average_temperature = temp
        self.sensor.chamber_sample_time = t
        return self.pi.update(self.cover, t)

    def test_opt_in(self):
        for profile in ('', 'ABS', 'MIXED'):
            self.start(profile)
            self.assertFalse(self.tick(100, 35.))
        for cfg in (dict(enabled=False), dict(pla_ki=0.)):
            self.pi = self.mod.load_config(self.config.copy_with(**cfg))
            self.start()
            self.assertFalse(self.tick(100, 35.))
        self.assertEqual(self.commands, [])

    def test_normal_and_paused(self):
        self.start()
        self.assertTrue(self.tick(100, 32.))
        self.cover.print_stats.state = 'paused'
        self.tick(104, 33.)
        self.assertEqual(self.commands, [])
        self.tick(105, 33.)
        self.assertAlmostEqual(self.fan.last_fan_value, .63)
        self.assertEqual(self.pi.get_status(105)['target'], 32.)
        self.events['print_stats:stop']()
        self.assertFalse(self.tick(110, 34.))

    def test_no_heater_competition(self):
        for key in ('panda_breath', 'dragonbreath', 'heater_generic panda_breath',
                    'heater_generic dragonbreath'):
            self.objects[key] = object()
            self.start()
            self.assertFalse(self.tick(100, 37.))
            del self.objects[key]
        self.assertEqual(self.commands, [])

    def test_soak_override_and_no_rearm(self):
        self.start('TPU', PI_BED='35')
        self.bed = (51., 50.)
        self.tick(100, 29.)
        self.bed = (50., 35.)
        self.tick(101, 29.)
        self.assertEqual(self.commands, [1.])
        self.bed = (36., 35.)
        self.tick(310, 29.)
        self.assertEqual(self.commands, [1., .6])
        self.bed = (48., 30.)
        self.tick(320, 29.)
        self.assertEqual(self.commands, [1., .6])

    def test_full_speed_and_latched_fault(self):
        self.start()
        self.tick(100, 32.)
        self.tick(101, 38.)
        self.assertEqual(self.commands, [1.])
        self.tick(102, 31.)
        with self.assertLogs(level='ERROR'):
            self.pi.update(self.cover, 110.)
        self.assertEqual(self.fan.last_fan_value, 1.)
        self.tick(200, 29.)
        self.assertEqual(self.pi.get_status(200)['state'], 'fault')
        self.assertEqual(self.fan.last_fan_value, 1.)
        self.assertEqual(len(self.messages), 1)

    def test_invalid_sensor_and_cover_loss(self):
        for bad in (float('nan'), float('inf'), -5., 0.):
            self.start()
            with self.assertLogs(level='ERROR'):
                self.tick(100, bad)
            self.assertEqual(self.pi.get_status(100)['state'], 'fault')
        self.cover._power_detected = False
        self.commands.clear()
        self.assertFalse(self.tick(110, 32.))
        self.assertEqual(self.commands, [])

    def test_override_timeout_and_pause(self):
        for event in ('paused', 'timeout', 'new_target'):
            self.fan.last_fan_value = .6
            self.cover.print_stats.state = 'printing'
            self.start(PI_BED='55')
            self.bed = (70., 70.)
            self.tick(100, 32.)
            self.bed = (65., 55.)
            self.tick(101, 32.)
            self.assertEqual(self.fan.last_fan_value, 1.)
            if event == 'paused':
                self.cover.print_stats.state = 'paused'
            if event == 'new_target':
                self.bed = (65., 54.)
            self.tick(702 if event == 'timeout' else 110, 32.)
            self.assertAlmostEqual(self.fan.last_fan_value, .6)

    def test_profile_and_gains(self):
        self.start('TPU')
        self.tick(101, 29.)
        self.tick(106, 30.)
        self.assertAlmostEqual(self.fan.last_fan_value, .615)
        self.events['pause_resume:cancel']()
        self.assertFalse(self.tick(110, 40.))
        for change in (dict(pla_kp=float('nan')), dict(pla_full=31), dict(min_speed=-1)):
            with self.assertRaises(ValueError):
                self.mod.load_config(self.config.copy_with(**change))

    def test_native_when_unavailable_or_reset(self):
        for field in ('dynamic_fan_control', '_power_detected'):
            setattr(self.cover, field, False)
            self.start()
            self.assertFalse(self.tick(105, 40.))
            setattr(self.cover, field, True)
        for event in ('print_stats:new_task_start', 'klippy:shutdown', 'gcode:request_restart'):
            self.start()
            self.events[event]()
            self.assertFalse(self.tick(110, 40.))
        for mode in (0, 2, 3):
            self.cover.purifier_mode = 1
            self.start()
            self.cover.purifier_mode = mode
            self.assertFalse(self.tick(110, 40.))
        self.assertEqual(self.commands, [])

    def test_shipped_defaults_are_inert(self):
        import configparser
        cfg = configparser.ConfigParser()
        cfg.read(ROOT / 'usr/local/share/firmware-config/extended/klipper/chamber_pi.cfg')
        values = cfg['chamber_pi']
        self.assertFalse(values.getboolean('enabled'))
        self.assertEqual(values.getfloat('min_speed'), 0.)
        self.assertEqual(values.getfloat('window'), .5)
        for material in ('pla', 'tpu'):
            self.assertEqual(values.getfloat(material + '_kp'), 0)
            self.assertEqual(values.getfloat(material + '_ki'), 0)

    def test_windows_do_not_mask_overrides(self):
        self.pi = self.mod.load_config(self.config.copy_with(window=.5))
        self.start('PLA', PI_BED='55')
        self.tick(100, 32.)
        self.tick(105, 32.5)
        self.assertEqual(self.commands, [])
        self.assertEqual(self.pi.get_status(105)['window'], .5)
        self.bed = (66., 55.)
        self.tick(106, 32.)
        self.bed = (55., 55.)
        self.tick(107, 31.7)
        self.sensor.last_temp = 38.
        self.pi.update(self.cover, 108.)
        self.assertEqual(self.commands, [1., .6, 1.])
        for bad in (-.1, 2., float('nan')):
            with self.assertRaises(ValueError):
                self.mod.load_config(self.config.copy_with(window=bad))

    def test_zero_floor_stops_and_restarts_without_low_duty_or_chatter(self):
        self.pi = self.mod.load_config(self.config.copy_with(min_speed=0.))
        self.start()
        self.tick(100, 32.)
        # Simulate small alternating demands inside the hysteresis band.
        for i, (request, expected) in enumerate([
                (.21, .21), (.10, .10), (.05, .10), (.02, 0.), (.04, 0.),
                (.07, 0.), (.08, .10), (.05, .10), (.02, 0.), (.30, .30)]):
            self.pi.loop.integral = self.pi.loop.speed = request
            self.tick(105 + 5*i, 32.)
            self.assertAlmostEqual(self.fan.last_fan_value, expected)
        self.assertEqual(len(self.commands), 6)
        self.tick(158, 38.)
        self.assertEqual(self.fan.last_fan_value, 1.)

    def test_zero_floor_regulates_to_off_then_bypasses_for_safety(self):
        self.pi = self.mod.load_config(self.config.copy_with(min_speed=0.))
        self.start('TPU')
        for t in range(100, 1000, 5):
            self.tick(t, 27.)
        self.assertEqual(self.fan.last_fan_value, 0.)
        self.assertTrue(all(d == 0. or d >= .10 for d in self.commands))
        self.tick(1000, 35.)
        self.assertEqual(self.fan.last_fan_value, 1.)
        with self.assertRaises(ValueError):
            self.mod.load_config(self.config.copy_with(min_speed=.04))


@unittest.skipUnless(os.environ.get('CHAMBER_ROOTFS'), 'requires unpacked Klipper')
class Packaged(unittest.TestCase):
    def test_sensor_timestamp(self):
        import sys
        from unittest.mock import patch
        with patch.dict(sys.modules, {'queuefile': NS()}):
            sensor_cls = module('temperature_sensor').PrinterSensorGeneric
        sensor = sensor_cls.__new__(sensor_cls)
        sensor.name = 'cavity'
        sensor.measured_min, sensor.measured_max = 100., 0.
        sensor.reactor = NS(monotonic=lambda: 91.)
        sensor.temperature_callback(500., 32.)
        self.assertEqual(sensor.chamber_sample_time, 91.)

    def test_native_loop_and_alarm(self):
        # Run actual packaged methods. Substitute clock, sensor and fan hardware.
        ctx = Policy()
        ctx.setUp()
        native = module('purifier')
        cover = native.Purifier.__new__(native.Purifier)
        cover.__dict__.update(vars(ctx.cover))
        ctx.objects.update(chamber_pi=ctx.pi, print_stats=cover.print_stats)
        cover.reactor = NS(update_timer=lambda *a: None, NOW=0., monotonic=lambda: 99.)
        cover._periodic_check_timer = cover._work_time_monitor_timer = None
        cover._handle_ready()
        self.assertIs(cover.chamber_pi, ctx.pi)
        cover.config_info = {}
        cover.desired_critical_min_temp_diff = 1.
        cover.dynamic_fan_control_default = 1
        cover.cool_check_timeout_interval = 240
        cover.dynamic_fan_power_adjust_interval = 50
        cover.cooling_fan_power_start_increment = 5
        cover.dynamic_fan_power_decrement = .05
        cover.set_inner_fan_speed = lambda value: None
        alarms = []
        cover._trigger_cooling_alarm = lambda: alarms.append(True)
        cmd = NS(get_float=lambda k, v, **kw: v, get_int=lambda k, v, **kw: v,
                 get={'PI_PROFILE': 'PLA'}.get, respond_info=ctx.messages.append)
        cover._setup_cool_chamber_mode(cmd)
        self.assertEqual(ctx.pi.profile, 'PLA')
        for t in range(100, 171):
            ctx.sensor.chamber_sample_time = t
            cover.average_temperature = ctx.sensor.last_temp = 31.
            cover._handle_cool_chamber_mode(t)
        self.assertLess(ctx.fan.last_fan_value, .6)
        # With falling temperature below 42 C the native loop would reduce speed.
        # The PI override above 38 C must retain full exhaust instead.
        cover.dynamic_fan_power_adjust_time = 0.
        cover.cool_check_last_adjust_temp = 43.
        cover.average_temperature = ctx.sensor.last_temp = 41.
        cover._handle_cool_chamber_mode(171.)
        self.assertEqual(ctx.fan.last_fan_value, 1.)
        cover.average_temperature = ctx.sensor.last_temp = 49.
        ctx.sensor.chamber_sample_time = 420.
        cover._handle_cool_chamber_mode(420.)
        self.assertEqual(alarms, [True])
        cover._reset_chamber_mode()
        self.assertIsNone(ctx.pi.profile)
        cmd.get = {}.get
        cover._setup_cool_chamber_mode(cmd)
        self.assertIsNone(ctx.pi.profile)
        cover.dynamic_fan_power_adjust_time = 0.
        cover._handle_cool_chamber_mode(421.)
        self.assertEqual(ctx.fan.last_fan_value, 1.)
