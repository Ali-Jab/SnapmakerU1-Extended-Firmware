# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional U1 chamber cooling policy. Only Purifier writes the exhaust output."""
import logging
import math


class CoolingPI:
    """Positive error asks for more cooling. Gains use duty fractions and seconds."""

    def __init__(self, kp, ki, minimum, bias, window=0.):
        self.kp, self.ki = kp, ki
        self.minimum = minimum
        self.window = window
        self.integral = self.speed = max(minimum, min(bias, 1.))
        self.running = self.speed >= .075

    def fan_command(self):
        """Map continuous demand to stop or the usable fan range."""
        if self.minimum:
            return self.speed
        if self.speed <= .025:
            self.running = False
        elif self.speed >= .075:
            self.running = True
        return max(.10, self.speed) if self.running else 0.

    def step(self, error, dt):
        # A zero half-width preserves the original point controller, including
        # its return to integral bias at zero error.
        if self.window:
            if abs(error) <= self.window:
                return self.speed
            error -= math.copysign(self.window, error)
        # Bound both the command and the integrator contribution at the current
        # slew limits. A large P term alone must not wind up the integrator.
        low = max(self.minimum, self.speed - .01 * dt)
        high = min(1., self.speed + .01 * dt)
        request = self.integral + self.kp * error
        delta = self.ki * error * dt
        if delta > 0:
            delta = min(delta, max(0., high - request))
        else:
            delta = max(delta, min(0., low - request))
        self.integral += delta
        self.speed = max(low, min(high, request + delta))
        return self.speed


class ChamberPI:
    # Heater integrations currently have their own controllers. Neither is a
    # second actuator for this cooling-only policy.
    HEATERS = ('panda_breath', 'dragonbreath', 'heater_generic panda_breath',
               'heater_generic dragonbreath')

    def __init__(self, config):
        self.printer = config.get_printer()
        self.enabled = config.getboolean('enabled', False)

        def setting(key, default, low, high):
            value = config.getfloat(key, default, minval=low, maxval=high)
            if not math.isfinite(value):
                raise config.error('Non-finite chamber_pi setting: ' + key)
            return value

        self.minimum = setting('min_speed', .2, 0., 1.)
        self.window = setting('window', 0., 0., 1.)
        if 0. < self.minimum < .1:
            raise config.error('Use min_speed 0 for stop/start or at least 0.1 for continuous exhaust')
        self.profiles = {}
        for name, target, full in (('pla', 32., 38.), ('tpu', 29., 35.)):
            target = setting(name + '_target', target, 20., 40.)
            full = setting(name + '_full', full, target + 1., 45.)
            kp = setting(name + '_kp', 0., 0., 1.)
            ki = setting(name + '_ki', 0., 0., .1)
            if kp and ki:
                self.profiles[name.upper()] = (target, full, kp, ki)
        for event in ('print_stats:new_task_start', 'print_stats:stop',
                      'pause_resume:cancel', 'klippy:shutdown', 'gcode:request_restart'):
            self.printer.register_event_handler(event, self.reset)
        self.reset()

    def reset(self, *args):
        self.loop = self.profile = self.target = self.fault = self.last_step = None
        self.bed_target = self.cool_until = None
        self.soaked = False
        self.state = 'native'

    def start(self, cover, gcmd):
        self.reset()
        profile = gcmd.get('PI_PROFILE', '').upper()
        if not self.enabled or profile not in self.profiles:
            return
        if (not cover.dynamic_fan_control or not cover._power_detected
                or cover.print_stats is None or cover.print_stats.state != 'printing'
                or any(self.printer.lookup_object(name, None) is not None for name in self.HEATERS)):
            return
        target, full, kp, ki = self.profiles[profile]
        if not 0 < cover.desired_chamber_temp < cover.critical_chamber_temp:
            return
        self.profile, self.target = profile, target
        self.full = min(full, cover.critical_chamber_temp)
        self.loop = CoolingPI(kp, ki, self.minimum, cover._exhaust_fan.fan.last_fan_value,
                              window=self.window)
        self.state = 'regulating'
        try:
            bed = float(gcmd.get('PI_BED', '0'))
        except ValueError:
            bed = 0.
        if 0 < bed <= 100:
            self.bed_target = bed

    def _cooling_bed(self, cover, now):
        if self.bed_target is None:
            return False
        bed, target = self.printer.lookup_object('heater_bed').heater.get_temp(now)
        if not self.soaked:
            self.soaked = target > self.bed_target + 2. and bed > self.bed_target + 2.
            return False
        if self.cool_until is None and target > self.bed_target:
            return False
        if self.cool_until is None:
            self.cool_until = now + 600.
        if (target != self.bed_target or not math.isfinite(bed)
                or bed <= target + 1.5 or now >= self.cool_until
                or cover.print_stats.state != 'printing'):
            self.bed_target = None
            return False
        return True

    def _demand(self, cover, now):
        sensor = cover.external_temp_sensor
        temp = cover.average_temperature
        raw = sensor.last_temp
        stamp = getattr(sensor, 'chamber_sample_time', None)
        # A callback earlier in this reactor iteration may have been stamped
        # just after the reactor captured the timer's eventtime.
        if (stamp is None or not -.5 <= now - stamp <= 5.
                or not 0 < raw < 120. or (temp is not None and not 0 < temp < 120.)):
            raise ValueError('invalid or stale chamber sensor')
        # Overrides bypass slew limiting and freeze the PI state. Keep the
        # original purifier's separate alarm and print pause path running.
        cooldown = self._cooling_bed(cover, now)
        if cover.critical_temp_reported or max(raw, temp or raw) >= self.full:
            self.state = 'full'
            self.last_step = now
            return 1.
        if cooldown:
            self.state = 'bed_cooldown'
            self.last_step = now
            return 1.
        self.state = 'regulating'
        if self.last_step is None or temp is None:
            self.last_step = now
        elapsed = now - self.last_step
        if elapsed >= 5.:
            self.last_step = now
            self.loop.step(temp - self.target, 5.)
        return self.loop.fan_command()

    def update(self, cover, now):
        """Return True iff PI owns this cool-mode tick, including overrides."""
        if self.loop is None:
            return False
        if (not cover._power_detected or cover.purifier_mode != 1
                or cover.print_stats.state not in ('printing', 'paused')):
            self.reset()
            return False
        if self.fault is None:
            try:
                demand = self._demand(cover, now)
            except Exception as exc:
                self.fault = str(exc)
                self.state = 'fault'
                logging.exception('chamber_pi: full exhaust until mode reset')
                cover.gcode.respond_info('Chamber PI fault, requesting full exhaust: ' + self.fault)
        if self.fault is not None:
            demand = 1.
        if abs(cover._exhaust_fan.fan.last_fan_value - demand) > .0001:
            cover.set_exhaust_fan_speed(demand)
        return True

    def get_status(self, eventtime):
        return {'enabled': self.enabled, 'profile': self.profile, 'state': self.state,
                'target': self.target, 'window': self.window, 'fault': self.fault,
                'pi_speed': self.loop.speed if self.loop else None}


def load_config(config):
    return ChamberPI(config)
