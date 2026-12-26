# -*- coding: utf-8 -*-
"""SR900 driver tests against the simulated roaster, running 40x too fast.

Run with: python -m unittest discover tests
"""
import asyncio
import logging
import time
import unittest

from openroast import sr900 as p
from openroast.sr900_sim import Machine, SimLink

SCALE = 1 / 40.0
logging.disable(logging.CRITICAL)


class Protocol(unittest.TestCase):
    def test_token_bumps_zero_and_powers_of_two(self):
        self.assertEqual(p.command_token(bytes((1, 1, 3, 1, 0, 64)),
                                         (2, 7, 9, 100)),
                         bytes((130, 7, 9, 300 & 255)))

    def test_frames(self):
        f = p.new_frame(p.HEAT_SET, b'abcdef\x05\x00')
        self.assertTrue(p.valid_frame(f))
        self.assertEqual((len(f), f[13], f[14]), (34, 5, 0))
        f[20] ^= 1
        self.assertFalse(p.valid_frame(f))


class Roasting(unittest.TestCase):
    def setUp(self):
        self.m = Machine(SCALE)
        self.r = p.SR900(lambda: SimLink(self.m), SCALE)
        self.addCleanup(self.r.disconnect)

    def wait(self, condition, seconds, msg):
        end = time.monotonic() + seconds * SCALE
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(0.002)
        self.fail('%s (state %s, log %s)' % (
            msg, self.r.get_roaster_state(), self.m.log))

    def connect(self):
        self.r.auto_connect()
        self.wait(lambda: self.r.connected, 40, 'did not connect')

    def start(self, target=400, seconds=600):
        self.connect()
        self.r.target_temp = target
        self.r.fan_speed = 7
        self.r.time_remaining = seconds
        self.r.roast()
        self.wait(lambda: self.m.heat > 1, 15, 'no heat')

    def cooling(self):
        return self.m.cooling and self.m.heat == 0

    def test_connects_although_first_request_is_dropped(self):
        self.connect()
        self.assertEqual(self.m.log, ['settings'])
        self.assertEqual(self.r.connect_state, self.r.CS_CONNECTED)

    def test_bluetooth_that_never_answers_is_reported(self):
        class Hangs(object):
            is_open = False

            async def open(self, on_notify, on_found):
                await asyncio.sleep(3600)

            async def close(self):
                pass

        self.r = p.SR900(Hangs, SCALE)
        self.addCleanup(self.r.disconnect)
        self.r.auto_connect()
        self.assertIn('turn on', self.r.connect_message)
        self.wait(lambda: 'Bluetooth is not' in self.r.connect_message, 40,
                  'not reported')

    def test_holds_the_target(self):
        self.start(400)
        self.assertEqual(self.m.fan, 7)
        self.wait(lambda: abs(self.m.bean - 400) < 10, 200, 'target not reached')
        time.sleep(120 * SCALE)
        self.assertLess(abs(self.m.bean - 400), 25)
        self.assertEqual(self.m.log.count('start'), 1)

    def test_recipe_runs_to_the_end(self):
        steps = [(300, 5, 20, False), (420, 4, 20, False), (150, 9, 20, True)]
        seen = []

        def next_section():
            if not steps:
                return self.r.idle()
            temp, fan, secs, cool = steps.pop(0)
            seen.append(temp)
            self.r.cool() if cool else self.r.roast()
            self.r.target_temp, self.r.fan_speed = temp, fan
            self.r.time_remaining = secs

        self.assertTrue(self.r.set_state_transition_func(next_section))
        self.connect()
        next_section()
        self.wait(lambda: self.cooling(), 80, 'never cooled')
        self.assertEqual(seen, [300, 420, 150])
        self.wait(lambda: 'stop' in self.m.log, 40, 'never stopped')
        self.assertEqual(self.m.log.count('start'), 1)
        self.wait(lambda: self.r.get_roaster_state() == 'idle', 400, 'not idle')

    def test_refused_stop_does_not_cool_forever(self):
        self.start(450)
        self.wait(lambda: self.m.bean > 300, 100, 'not hot')
        self.r.idle()
        self.wait(self.cooling, 5, 'not cooling')
        self.wait(lambda: self.r.get_roaster_state() == 'cooling', 5, 'state')
        for _ in range(5):          # impatient user
            self.r.idle()
            time.sleep(5 * SCALE)
        self.assertEqual(self.m.log.count('stop'), 1)
        self.wait(lambda: self.r.get_roaster_state() == 'idle' and
                  self.m.state == p.MACHINE_IDLE, 400, 'never went idle')

    def test_recipe_does_not_reheat_after_roaster_ends_roast(self):
        self.r.set_state_transition_func(lambda: self.r.roast())
        self.start(400, seconds=30)
        self.m.cool()               # button on the roaster, or its timer
        self.wait(lambda: self.r.get_roaster_state() == 'cooling', 5, 'state')
        time.sleep(60 * SCALE)
        self.assertEqual(self.m.log.count('start'), 1)
        self.assertEqual(self.m.heat, 0)

    def test_resumes_control_after_connection_loss(self):
        self.start(400)
        self.m.reachable = False
        self.wait(lambda: not self.r.connected, 15, 'loss not noticed')
        self.assertIn('may still be heating', self.r.connect_message)
        self.m.reachable = True
        self.wait(lambda: self.r.connected, 40, 'no reconnect')
        self.assertEqual(self.r.get_roaster_state(), 'roasting')
        self.wait(lambda: abs(self.m.bean - 400) < 15, 200, 'no control')
        self.assertEqual(self.m.log.count('start'), 1)

    def test_section_ending_while_disconnected_cools_on_reconnect(self):
        self.r.set_state_transition_func(self.r.cool)
        self.start(400, seconds=20)
        self.m.reachable = False
        time.sleep(40 * SCALE)
        self.assertFalse(self.m.cooling)
        self.m.reachable = True
        self.wait(self.cooling, 40, 'cooling not delivered')

    def test_no_reheat_if_roaster_cooled_while_disconnected(self):
        self.start(400)
        time.sleep(30 * SCALE)
        self.m.reachable = False
        self.wait(lambda: not self.r.connected, 15, 'loss not noticed')
        self.m.cool()
        self.m.reachable = True
        self.wait(lambda: self.r.connected, 40, 'no reconnect')
        time.sleep(20 * SCALE)
        self.assertEqual(self.r.get_roaster_state(), 'cooling')
        self.assertTrue(self.cooling())

    def test_quitting_mid_roast_cools(self):
        self.start(400)
        self.r.disconnect()
        self.assertTrue(self.cooling())

    def test_bad_sensor_cuts_heat(self):
        self.start(400)
        for reading in (0, 65535):
            self.m.bean_fault = reading
            self.wait(lambda: self.m.heat == 0, 10, 'heat stayed on')
            self.m.bean_fault = None
            self.wait(lambda: self.m.heat > 0, 10, 'heat did not return')

    def test_unplugged_probe_stops_the_roast_for_good(self):
        self.r.set_state_transition_func(lambda: self.r.roast())
        self.m.bean_fault = 72
        self.start(400, seconds=60)
        self.wait(self.cooling, 60, 'kept heating')
        self.assertIn('probe', self.r.fault)
        time.sleep(60 * SCALE)
        self.assertTrue(self.cooling())
        self.assertEqual(self.m.log.count('start'), 1)

    def test_roast_started_at_the_roaster_is_left_alone(self):
        self.connect()
        self.m.command(p.new_frame(p.START_ROAST, bytes(6) + bytes(
            [10, 4, 6, 5, 0, 0])))
        self.wait(lambda: self.r.get_roaster_state() == 'roasting', 5, 'state')
        time.sleep(30 * SCALE)
        self.assertEqual((self.m.heat, self.m.fan, self.m.cooling),
                         (6, 5, False))

    def test_nothing_heats_without_a_start(self):
        self.connect()
        self.r.target_temp = 500
        time.sleep(30 * SCALE)
        self.assertEqual(self.m.max_heat, 0)


if __name__ == '__main__':
    unittest.main()
