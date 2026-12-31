# -*- coding: utf-8 -*-
"""SR700 driver tests against a fake serial port.

The driver's own processes run, in real time. The port records the packets the
roaster would receive.
"""
import atexit
import logging
import multiprocessing
import os
import signal
import struct
import sys
import time
import types
import unittest
from unittest import mock

import serial

from openroast import sr700
from openroast.controllers.recipe import Recipe

logging.disable(logging.CRITICAL)
ROASTING, COOLING, IDLE = b'\x04\x02', b'\x04\x04', b'\x02\x01'


def end(roaster):
    """Also what keeps it, and some 40 open files, until the program ends. With
    more than 1023 in all, later tests cannot open a serial port."""
    roaster.terminate()
    # They share memory with it, which the next one gets when it is free.
    for name in ('comm_process', 'time_process'):
        process = getattr(roaster, name, None)
        if process is not None:
            process.join(10)
            if process.is_alive():
                return
    atexit.unregister(roaster.disconnect)
    roaster.state_transition_callback_kill_event.set()
    roaster.state_transition_event.set()


class FakePort(object):
    """The roaster's end of the cable. Shared with the driver's processes."""
    def __init__(self):
        self.packets = multiprocessing.Manager().list()
        self.fail_reads = multiprocessing.Value('i', 0)
        self.fail_writes = multiprocessing.Value('i', 0)
        self.closed = multiprocessing.Value('i', 0)
        self.fail_opens = multiprocessing.Value('i', 0)
        self.silent = multiprocessing.Value('i', 0)
        self.temp = multiprocessing.Value('i', 200)
        self.buffer = b''

    def __call__(self, **settings):         # stands in for serial.Serial
        if self.fail_opens.value:
            self.fail_opens.value -= 1
            import termios
            raise termios.error(22, 'Invalid argument')
        return self

    def write(self, packet):
        if self.fail_writes.value:
            raise serial.SerialException('write failed')
        self.packets.append((time.monotonic(), bytes(packet)))
        if self.silent.value:
            return
        kind = b'\xAF' if packet[1] == 0x55 else b'\x63'
        self.buffer += (b'\xAA\xAA\x61\x74' + kind + packet[5:10] +
                        struct.pack('>H', self.temp.value) + b'\xAA\xFA')

    @property
    def in_waiting(self):
        if self.fail_reads.value:
            raise serial.SerialException('read failed')
        return len(self.buffer)

    def read(self, count):
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def close(self):
        self.closed.value = 1

    # what the roaster was told
    def last(self):
        p = self.packets[-1][1]
        return types.SimpleNamespace(state=p[5:7], fan=p[7], minutes=p[8] / 10,
                                     heat=p[9])


@unittest.skipIf(sys.platform == 'win32', 'the fake port needs fork')
class SR700(unittest.TestCase):
    def setUp(self):
        method = multiprocessing.get_start_method(allow_none=True)
        multiprocessing.set_start_method('fork', force=True)
        self.addCleanup(multiprocessing.set_start_method, method, force=True)
        self.port = FakePort()
        for name, value in (('serial.Serial', self.port),
                            ('find_device', lambda _: 'fake')):
            patch = mock.patch('openroast.sr700.' + name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.r = sr700.freshroastsr700(thermostat=True)
        self.addCleanup(end, self.r)
        self.recipe = Recipe(self.r, types.SimpleNamespace(
            roasttab_flag_update_controllers=lambda: None))
        self.r.set_state_transition_func(self.recipe.move_to_next_section)
        self.r.auto_connect()
        self.wait(lambda: self.r.connected, 10, 'did not connect')

    def wait(self, condition, seconds, msg):
        end = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > end:
                self.fail(msg)
            time.sleep(.02)

    def start(self, target=450):
        self.r.target_temp = target
        self.r.fan_speed = 5
        self.r.time_remaining = 300
        self.r.roast()
        self.wait(lambda: self.port.last().heat == 3, 5, 'no heat')
        self.assertEqual(self.port.last().state, ROASTING)

    def assertCooling(self):
        last = self.port.last()
        self.assertEqual((last.state, last.heat, last.fan, last.minutes),
                         (COOLING, 0, 9, 3.0))

    def test_heat_by_hand(self):
        self.start()
        self.r.manual_level = 3
        self.wait(lambda: self.r.heater_level == 3, 5, 'not by hand')
        self.r.manual_level = 0
        self.wait(lambda: self.r.heater_level == 0, 5, 'not off')
        self.r.manual_level = 8
        self.wait(lambda: self.r.heater_level == 8, 5, 'not full')
        self.port.temp.value = sr700.MANUAL_LIMIT + 5
        self.wait(lambda: self.r.heater_level == 0, 6, 'on although too hot')
        self.port.temp.value = 300
        self.wait(lambda: self.r.heater_level == 8, 6, 'stays off')
        with self.assertRaises(sr700.RoasterValueError):
            self.r.manual_level = 9
        self.r.cool()
        time.sleep(1)
        self.assertEqual(self.port.last().heat, 0)

    def test_new_gains_wait_for_the_next_roast(self):
        """200 degrees and a target of 450: full heat with the usual gains."""
        self.start()
        self.wait(lambda: self.r.heater_level == 8, 5, 'no full heat')
        self.r.gains = (0.004, 0, 0)            # 250 * 0.004 = level 1
        time.sleep(5)                           # longer than a heater cycle
        self.assertEqual(self.r.heater_level, 8)
        self.r.idle()
        time.sleep(1)
        self.r.time_remaining = 300
        self.r.roast()
        time.sleep(5)
        self.assertEqual(self.r.get_roaster_state(), 'roasting')
        self.assertEqual(self.r.heater_level, 1)

    def test_temperature_is_read(self):
        self.port.temp.value = 321
        self.wait(lambda: self.r.current_temp == 321, 2, 'not read')

    def test_closing_during_a_roast_cools(self):
        self.start()
        self.r.disconnect()
        # The program ends right after this, and the driver's processes with it.
        self.assertCooling()
        self.assertTrue(self.port.closed.value)

    def test_closing_cools_even_if_the_section_ends_just_then(self):
        self.start()
        self.recipe.load_recipe_json({'steps': [
            dict(targetTemp=300, fanSpeed=5, sectionTime=60)] * 9})
        self.r.time_remaining = 0
        self.r.disconnect()
        self.assertCooling()

    def test_closing_while_cooling_goes_on_cooling(self):
        self.start()
        self.recipe.cool_beans()
        time.sleep(.6)
        self.r.disconnect()
        last = self.port.last()
        self.assertEqual((last.state, last.heat, last.fan), (COOLING, 0, 9))

    def test_closing_while_idle_does_not_start_anything(self):
        time.sleep(.6)
        self.r.disconnect()
        self.assertTrue(self.port.closed.value)
        # The first packets connect.
        self.assertEqual({p[5:7] for _, p in self.port.packets[3:]}, {IDLE})

    def test_failing_reads_end_the_roast(self):
        self.start()
        self.port.fail_reads.value = 1
        self.wait(lambda: not self.r.connected, 5, 'read failures ignored')
        # It tries to connect again right away, so this is not the last packet.
        self.assertIn(COOLING + bytes((9, 30, 0)),
                      [p[5:10] for _, p in self.port.packets[-30:]])
        self.assertNotEqual(self.r.get_roaster_state(), 'roasting')
        self.assertIn('Lost the connection', self.r.fault)

    def test_reconnects_and_cools(self):
        for start, end in ((self.start, None), (self.start, self.r.cool)):
            start()
            if end:
                end()
                time.sleep(.5)
            self.port.fail_reads.value = self.port.fail_writes.value = 1
            self.wait(lambda: not self.r.connected, 6, 'not noticed')
            time.sleep(1)               # attempts to connect fail
            self.port.fail_reads.value = self.port.fail_writes.value = 0
            self.wait(lambda: self.r.connected, 6, 'did not reconnect')
            time.sleep(.6)
            self.assertCooling()

    def test_cools_and_ends_if_the_program_is_killed(self):
        """The driver's processes used to go on heating by themselves."""
        def program(pids):
            r = sr700.freshroastsr700(thermostat=True)
            r.auto_connect()
            while not r.connected:
                time.sleep(.05)
            r.target_temp, r.fan_speed, r.time_remaining = 450, 5, 300
            pids[:] = [r.comm_process.pid, r.time_process.pid]
            r.roast()
            time.sleep(60)
        self.r.disconnect()
        port = self.port = FakePort()
        pids = multiprocessing.Array('i', 2)
        with mock.patch('openroast.sr700.serial.Serial', port):
            # not a daemon, those may not have processes of their own
            victim = multiprocessing.Process(target=program, args=(pids,))
            victim.start()
        self.wait(lambda: port.packets and port.last().heat == 3, 10, 'no heat')
        os.kill(victim.pid, signal.SIGKILL)
        victim.join()

        def gone(pid):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
        self.wait(lambda: all(gone(p) for p in pids[:]), 5, 'still running')
        self.assertCooling()

    def test_port_that_goes_away_while_it_is_opened(self):
        self.r.disconnect()
        self.port.fail_opens.value = 3
        self.r.auto_connect()
        self.wait(lambda: self.r.connected, 12, 'gave up')
        self.assertEqual(self.port.fail_opens.value, 0)

    def test_cool_after_stop(self):
        self.start()
        time.sleep(.6)
        self.r.idle()                       # STOP by mistake
        self.wait(lambda: self.port.last().state == IDLE, 2, 'not stopped')
        del self.port.packets[:]
        self.recipe.cool_beans()
        time.sleep(1.5)
        self.assertCooling()
        sent = [p for _, p in self.port.packets]
        states = [p[5:7] for p in sent]
        while states[0] == IDLE:
            states.pop(0)
        self.assertEqual(states[:2], [ROASTING] * 2)    # else it is ignored
        self.assertEqual(set(states[2:]), {COOLING})
        self.assertEqual({p[9] for p in sent}, {0})     # never any heat
        self.assertGreater(self.r.time_remaining, 170)

    def test_cool_right_after_roasting_is_sent_at_once(self):
        self.start()
        time.sleep(.6)
        self.r.cool()
        time.sleep(.6)
        states = [p[5:7] for _, p in self.port.packets]
        first = states.index(COOLING)
        self.assertEqual(set(states[first:]), {COOLING})

    def test_goes_on_cooling_after_a_restart(self):
        self.r.disconnect()
        del self.port.packets[:]
        self.r.resume_cooling(90)
        self.r.auto_connect()
        self.wait(lambda: self.r.connected, 10, 'did not connect')
        time.sleep(1)
        states = [p[5:7] for _, p in self.port.packets if p[1] == 0xAA]
        self.assertNotIn(IDLE, states)          # that would end the cooling
        self.assertEqual(states[0], ROASTING)   # else it does not cool
        self.assertEqual(set(states[1:]), {COOLING})
        self.assertEqual({p[9] for _, p in self.port.packets}, {0})
        self.assertIsNone(self.r.fault)
        self.assertGreater(self.r.time_remaining, 80)

    def test_recipe_does_not_go_on_after_a_fault(self):
        self.recipe.load_recipe_json({'steps': [
            dict(targetTemp=450, fanSpeed=5, sectionTime=60)] * 3})
        self.start()
        self.port.silent.value = 1
        self.wait(lambda: self.r.fault, 13, 'silence not noticed')
        self.assertIn('no usable temperature', self.r.fault)
        time.sleep(.6)
        self.assertCooling()
        self.r.time_remaining = 0           # cooled
        self.wait(lambda: self.r.get_roaster_state() == 'idle', 4, 'not idle')
        self.port.silent.value = 0
        self.start()                        # the user starts another roast
        self.assertIsNone(self.r.fault)

    def test_impossible_reading_does_not_stop_the_roast(self):
        for bad in (30000, 20):
            self.start()
            self.port.temp.value = bad
            time.sleep(1)
            self.assertEqual(self.r.get_roaster_state(), 'roasting')
            self.port.temp.value = 200
            time.sleep(.6)
            self.assertEqual(self.r.current_temp, 200)

    def test_too_hot_stops_the_heat_then_the_roast(self):
        self.start()
        self.port.temp.value = 600
        self.wait(lambda: self.r.fault, 13, 'not stopped')
        time.sleep(.6)
        self.assertCooling()

    def test_cool_pulses(self):
        self.port.temp.value = 440
        self.r.target_temp = 150            # no heat at all
        for on, expected in ((False, ROASTING), (True, COOLING)):
            self.r.cool_pulses = on
            self.r.fan_speed = 5
            self.r.time_remaining = 300
            seen = len(self.port.packets)
            self.r.roast()
            time.sleep(7.5)
            sent = [(p[5:7], p[9]) for _, p in self.port.packets[seen + 1:]]
            self.assertEqual(set(sent[:15]), {(ROASTING, 0)})
            self.assertEqual(sent[-1], (expected, 0))
            # The application still sees a roast.
            self.assertEqual(self.r.get_roaster_state(), 'roasting')
            self.r.idle()
            time.sleep(.6)
            self.assertEqual(self.port.last().state, IDLE)

    def test_cool_wins_over_cool_pulses(self):
        self.r.cool_pulses = True
        self.test_cool_during_an_unheated_pulse_lasts()

    def test_single_read_failure_is_tolerated(self):
        self.start()
        self.port.fail_reads.value = 1
        time.sleep(.3)
        self.port.fail_reads.value = 0
        time.sleep(1.5)
        self.assertTrue(self.r.connected)
        self.assertEqual(self.r.get_roaster_state(), 'roasting')
        self.assertIsNone(self.r.fault)

    def test_unplugged_cable(self):
        self.start()
        self.port.fail_reads.value = self.port.fail_writes.value = 1
        self.wait(lambda: not self.r.connected, 6, 'not noticed')
        self.assertNotEqual(self.r.get_roaster_state(), 'roasting')
        self.assertIn('Lost the connection', self.r.fault)

    def test_unplugged_while_idle_is_no_fault(self):
        self.port.fail_reads.value = self.port.fail_writes.value = 1
        self.wait(lambda: not self.r.connected, 6, 'not noticed')
        self.assertIsNone(self.r.fault)

    def test_cool_during_an_unheated_pulse_lasts(self):
        # Near the target the heat is pulsed. The freshroastsr700 repository
        # has a version that heats again when COOL comes between two pulses.
        self.start()
        time.sleep(4)
        self.port.temp.value = 440
        self.wait(lambda: 2 <= self.r.heater_level <= 6, 10, 'no pulses')
        time.sleep(2)
        self.wait(lambda: self.r.heat_setting == 0, 5, 'always heated')
        self.r.cool()
        time.sleep(.6)
        seen = len(self.port.packets)
        time.sleep(3)
        later = {(p[5:7], p[9]) for _, p in self.port.packets[seen:]}
        self.assertEqual(later, {(COOLING, 0)})


class Watch(unittest.TestCase):
    def run_watch(self, temp, target, level, seconds=400):
        watch = sr700.RoastWatch()
        for t in range(seconds):
            fault = watch.update(t, t, temp(t), target, level(t))
            if fault:
                return fault, t
        return None

    def test_faults(self):
        fault, t = self.run_watch(lambda t: 150, 400, lambda t: 8)
        self.assertEqual((fault, t), (sr700.FAULT_COLD, 121))
        fault, t = self.run_watch(lambda t: 300 + t, 250, lambda t: 0)
        self.assertEqual((fault, t), (sr700.FAULT_HOT, 31))

    def test_normal_roasts(self):
        for name, args in (
                ('slow start', (lambda t: max(150, 100 + t), 400,
                                lambda t: 8)),
                ('low target', (lambda t: 150, 160, lambda t: 1)),
                ('target lowered', (lambda t: max(200, 450 - t), 200,
                                    lambda t: 0)),
                ('at the target', (lambda t: 400 + t % 9, 400,
                                   lambda t: t % 3)),
                ('full heat, no progress', (lambda t: 430, 490,
                                            lambda t: 8))):
            with self.subTest(name):
                self.assertIsNone(self.run_watch(*args))


class NeverConnected(unittest.TestCase):
    @unittest.skipIf(sys.platform == 'win32', 'needs fork')
    def test_closing_returns_at_once(self):
        method = multiprocessing.get_start_method(allow_none=True)
        multiprocessing.set_start_method('fork', force=True)
        self.addCleanup(multiprocessing.set_start_method, method, force=True)
        r = sr700.freshroastsr700(thermostat=True)
        self.addCleanup(end, r)
        before = time.monotonic()
        r.disconnect()
        self.assertLess(time.monotonic() - before, .5)


if __name__ == '__main__':
    unittest.main()
