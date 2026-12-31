"""The roasting computer: a phone and a key instead of a screen."""
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

try:
    import pty
    import tty
except ImportError:
    pty = None

from openroast import keys, phone, roasters, station, store, thermometer
from openroast.qt import QtCore
from tests.test_features import FakeRoaster, Home, app, build

HEADER = {'X-Openroast': '1'}


def event(value=1, code=57, kind=1):
    return keys.EVENT.pack(0, 0, kind, code, value)


class FakeKeys(object):
    present = True

    def start(self):
        pass

    stop = start


class TestStation(Home):
    def setUp(self):
        super().setUp()
        self.r = FakeRoaster()
        self.recipe, self.tab = build(self.r)
        patch = mock.patch.object(thermometer, 'ports', lambda: [])
        patch.start()
        self.addCleanup(patch.stop)
        self.server = self.tab.phone = phone.Phone()
        self.keys = FakeKeys()
        self.s = station.Station(self.tab, self.server, self.keys)
        self.s.start(port=0, host='127.0.0.1')
        self.addCleanup(self.s.stop)
        folder = os.path.join(self.home, 'Documents/Openroast/Recipes')
        for path, name in (('Starting Points/a.json', 'Aaa'),
                           ('My Recipes/z.json', 'Panama')):
            path = os.path.join(folder, path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as f:
                json.dump(dict(roastName=name, steps=[
                    dict(targetTemp=400, sectionTime=60, fanSpeed=6),
                    dict(targetTemp=450, sectionTime=60, fanSpeed=5),
                    dict(cooling=True, sectionTime=60, fanSpeed=9)]), f)
        with open(os.path.join(folder, 'broken.json'), 'w') as f:
            f.write('{')

    def web(self, path, body=None, headers=HEADER):
        """Ask as a phone does, while the window goes on."""
        url = 'http://127.0.0.1:%d/%s/%s' % (
            self.server.port, roasters.phone_settings()[1], path)
        found = []

        def run():
            try:
                with urllib.request.urlopen(urllib.request.Request(
                        url, data=body, headers=headers), timeout=9) as a:
                    found.append((a.status, a.read()))
            except urllib.error.HTTPError as error:
                found.append((error.code, b''))
        thread = threading.Thread(target=run)
        thread.start()
        while thread.is_alive():
            app.processEvents()
            time.sleep(.002)
        return found[0]

    def tell(self, what, value=None):
        status, body = self.web('do', json.dumps(
            dict(do=what, value=value)).encode())
        self.assertEqual(status, 200)
        return json.loads(body)['why']

    def key(self, code=57):
        self.s.key_pressed(code)
        app.processEvents()

    def test_the_choice_stays(self):
        self.s.choose_again()                       # nothing was chosen yet
        self.assertFalse(self.recipe.check_recipe_loaded())
        self.assertEqual(self.tell('load', os.path.join('My Recipes', 'z.json')),
                         '')
        self.assertEqual(self.tell('grams', 149), '')

        def again(**changes):
            self.recipe.clear_recipe()
            self.tab.green.setValue(self.tab.green.minimum())
            kept = store.read_json(store.chosen_path(), dict)
            store.write_json(store.chosen_path(), dict(kept, **changes))
            self.s.choose_again()
            state = self.s.state()
            return state['recipe'], state['grams']
        self.assertEqual(again(), ('Panama', 149))
        self.assertFalse(self.s.waiting())          # it does not start by itself
        self.assertEqual(again(at=5), ('Panama', None))     # of another day
        self.assertEqual(again(recipe='gone.json'), (None, None))
        self.assertEqual(again(recipe=['x'], at='y'), (None, None))

    def test_weights_of_the_last_roast(self):
        self.assertIsNone(self.s.state()['last'])
        self.assertIn('no roast', self.tell('weighed', {'roasted': 131}))
        os.makedirs(store.roasts_folder(), exist_ok=True)
        path = os.path.join(store.roasts_folder(), '2026-01-01_10-00-00.csv')
        with open(path, 'w') as f:
            f.write('Seconds,Temperature\n1,300\n')
        store.write_notes(path, dict(recipe='Java, lighter', tube=True))
        for bad in (131, {}, {'bean': 5}, {'roasted': '131'}, {'roasted': 5},
                    {'green': True}):
            self.assertIn('400', self.tell('weighed', bad))
        self.tab.graphWidget.autosavePath = path
        self.assertEqual(self.tell('weighed', {'green': 149}), '')
        self.assertIn('less', self.tell('weighed', {'roasted': 150}))
        self.assertEqual(self.tell('weighed', {'roasted': 131}), '')
        self.assertEqual(self.s.state()['last'], dict(
            name='Java, lighter', green=149, roasted=131, lost=12.1))
        self.assertEqual(store.read_notes(path), dict(
            recipe='Java, lighter', tube=True, green='149', roasted='131'))
        self.assertEqual(self.tab.graphWidget.notes['roasted'], '131')
        self.r.state = 'roasting'
        self.assertIn('Not during', self.tell('weighed', {'roasted': 120}))
        self.assertIsNone(self.s.state()['last'])

    def test_roast_from_the_phone(self):
        found = json.loads(self.web('recipes')[1])
        self.assertEqual([r['name'] for r in found], ['Panama', 'Aaa'])
        self.assertEqual(found[0]['heat'], 122)
        self.assertEqual((found[0]['bean'], found[0]['kind'],
                          found[0]['roasted']), ('Panama', '', ''))
        self.assertIn('recipe', self.tell('roast'))
        self.key()
        self.assertEqual(self.r.state, 'idle')
        self.assertEqual(self.tell('load', found[0]['id']), '')
        self.assertEqual(self.tell('grams', 113), '')
        state = self.s.state()
        self.assertEqual((state['grams'], state['ounces']), (113, 4))
        self.assertEqual(self.tab.graphWidget.notes['green'], '113')
        self.assertIn('255', self.tell('grams', 400))
        self.assertEqual(self.tell('ounces', 5), '')
        self.assertEqual(self.s.state()['grams'], 142)
        self.assertEqual(self.r.fan_speed, 7)
        self.key()
        self.assertEqual(self.r.state, 'idle')      # not without the phone
        self.assertEqual(self.tell('roast'), '')
        self.assertEqual(self.r.state, 'idle')      # not without the key
        self.tab.update_data()
        shown = json.loads(self.web('state')[1])['station']
        self.assertEqual((shown['recipe'], shown['ounces'], shown['key']),
                         ('Panama', 5, True))
        self.assertGreater(shown['waiting'], 50)
        self.key()
        self.assertEqual(self.r.state, 'roasting')
        self.key()                                  # bounced
        self.assertEqual(self.r.state, 'roasting')
        for _ in range(20):
            self.tab.graphWidget.graph_tick()
        self.assertEqual(self.tell('mark', 'CHARGE'), '')
        self.assertIn('CHARGE', self.tab.graphWidget.events)
        left = self.r.time_remaining
        self.assertEqual(self.tell('more'), '')
        self.assertEqual(self.r.time_remaining, left + 30)
        for what in ('load', 'tube', 'roast'):
            self.assertIn('Not during', self.tell(what, found[1]['id']))
        fan = self.r.fan_speed
        self.assertEqual(self.tell('ounces', 5), '')
        self.assertEqual((self.tab.ounces(), self.r.state, self.r.fan_speed),
                         (5, 'roasting', fan))
        self.tab.next_section()                     # one more than for 4 oz
        self.assertEqual(self.r.fan_speed, 6)
        self.assertEqual(self.tab.graphWidget.notes['green'], '142')
        self.s._started -= 5
        self.key()
        self.assertEqual(self.r.state, 'cooling')
        self.assertIn('Only while', self.tell('more'))  # no heat from it
        self.key()
        self.assertEqual(self.r.state, 'cooling')
        # Again: from the first step, with an empty graph.
        self.r.state = 'idle'
        self.tab.update_data()
        self.assertEqual(self.tell('roast'), '')
        self.assertEqual(self.recipe.get_current_step_number(), 0)
        self.assertFalse(self.tab.graphWidget.graphXValueList)

    def ready(self):
        self.s.do('load', os.path.join('My Recipes', 'z.json'))
        self.s.do('roast')

    def test_when_the_key_does_not_start(self):
        def late():
            self.s._until = time.monotonic() - 1

        def unplugged():
            self.keys.present = False

        def lost():
            self.r.connected = False
        for change in (late, unplugged, lost, lambda: self.s.do('cancel'),
                       lambda: self.s.do('ounces', 9)):
            self.r.connected = self.keys.present = True
            self.ready()
            self.assertTrue(self.s.waiting())
            change()
            self.key()
            self.assertEqual(self.r.state, 'idle')
        with self.assertRaisesRegex(station.Refused, 'too much'):
            self.s.do('roast')
        self.s.do('ounces', 7)
        with self.assertRaisesRegex(station.Refused, 'too much'):
            self.s.do('roast')
        self.s.do('tube', True)
        self.s.do('roast')
        self.key()
        self.assertEqual(self.r.state, 'roasting')

    def test_key_cools_while_the_window_hangs(self):
        self.ready()
        self.key()
        self.s._started -= 5
        thread = threading.Thread(target=self.s.key_pressed, args=(57,))
        thread.start()
        thread.join()
        self.assertEqual(self.r.state, 'cooling')   # no processEvents()

    def test_taught_keys(self):
        self.ready()
        self.s.do('teach', True)
        with self.assertRaises(station.Refused):
            self.s.do('skip')               # one has to cool
        for code in (30, 30, 48, 46, 115, 114):
            self.assertTrue(self.s.state()['teach'])
            self.key(code)
        self.s.do('skip')
        self.assertIsNone(self.s.state()['teach'])
        self.assertEqual(self.r.state, 'idle')
        self.assertEqual(roasters.key_jobs(), {
            30: station.GO, 48: station.CRACK, 46: station.MORE,
            115: station.HOTTER, 114: station.COOLER})
        self.s.do('roast')
        for code in (48, 46, 99):
            self.key(code)
            self.assertEqual(self.r.state, 'idle')
        self.key(30)
        self.assertEqual(self.r.state, 'roasting')
        self.s._started -= 5
        target, left = self.r.target_temp, self.r.time_remaining
        self.key(115), self.key(115), self.key(114)
        self.assertEqual(self.r.target_temp, target + 5)
        self.key(46)
        self.assertEqual(self.r.time_remaining, left + 30)
        self.tab.graphWidget.graph_tick()
        self.key(48), self.key(48)
        self.assertIn('1C START', self.tab.graphWidget.events)
        self.key(99)
        self.assertEqual(self.r.state, 'roasting')
        self.key(30)
        self.assertEqual(self.r.state, 'cooling')
        self.key(115)
        self.assertEqual(self.r.target_temp, 150)

    def test_everything_with_the_knob(self):
        self.s._jobs = {30: station.GO, 48: station.CRACK, 115: station.HOTTER,
                        114: station.COOLER, 113: station.CHARGE}

        def menu():
            return self.s.state()['menu']
        self.assertIsNone(menu())
        self.key(115)
        self.assertIn('Panama (1 of 2)', menu())
        self.key(115)
        self.assertIn('Aaa (2 of 2)', menu())
        self.key(115), self.key(114), self.key(115)
        self.assertIn('Panama', menu())
        self.key(30)                    # nothing is ready yet
        self.assertEqual(self.r.state, 'idle')
        self.key(113)
        self.assertIn('not set', menu())
        self.key(115), self.key(115)
        self.assertIn('5 oz', menu())
        self.assertFalse(self.s.waiting())
        self.key(113)
        self.assertIsNone(menu())
        self.assertTrue(self.s.waiting())
        self.key(115)                   # to change it is not to be ready
        self.assertFalse(self.s.waiting())
        self.s._menu_ends = 0
        self.assertIsNone(menu())
        self.key(113), self.key(113)
        for _ in range(20):
            self.key(115)
        self.assertIn('9 oz', menu())
        self.key(113)
        self.assertIn('too much', self.tab.alarmButton.text())
        self.key(30)
        self.assertEqual(self.r.state, 'idle')
        self.key(113), self.key(113)
        for _ in range(9):
            self.key(114)
        self.key(113)
        self.assertTrue(self.tab.alarmButton.isHidden())
        self.key(30)
        self.assertEqual((self.r.state, self.tab.ounces()), ('roasting', 4.5))
        self.key(113)                   # now it marks
        self.tab.graphWidget.graph_tick()
        self.key(113)
        self.assertIn('CHARGE', self.tab.graphWidget.events)
        self.assertIsNone(menu())

    def test_probe_in_the_beans(self):
        shown = lambda: json.loads(self.web('state')[1])
        self.ready()
        self.tab.update_data()
        self.assertEqual((shown()['air'], shown()['station']['probe']),
                         (None, None))
        self.s.probe._reading = (333.0, time.monotonic() + 60)
        self.s.follow_probe()
        self.tab.update_data()
        found = shown()
        self.assertEqual((found['beans'], found['air'],
                          found['station']['probe']),
                         (333.0, self.r.current_temp, 'used'))
        self.key()
        self.s.probe._reading = (None, 0)
        self.s.follow_probe()
        self.tab.update_data()
        found = shown()
        self.assertEqual((found['beans'], found['station']['probe']),
                         (None, 'silent'))

    def test_bad_commands(self):
        for body in (b'x', b'[]', b'{}', b'"do"', b' ' * 3000):
            self.assertEqual(self.web('do', body)[0], 400, body[:9])
        self.assertEqual(self.web('do', b'{"do":"roast"}', {})[0], 404)
        for what, value in (('idle', None), (['load'], None), ({}, None),
                            ('load', '../../x.json'), ('load', 5),
                            ('load', 'broken.json'), ('ounces', '5'),
                            ('ounces', 99), ('ounces', True),
                            ('mark', 'DROP'), ('mark', 'CHARGE'),
                            ('mark', {}), ('more', None)):
            self.assertTrue(self.tell(what, value), (what, value))
        self.s.do('load', os.path.join('My Recipes', 'z.json'))
        with mock.patch.object(self.s, 'ANSWER', 0.05):
            answers = []
            thread = threading.Thread(
                target=lambda: answers.append(self.s.ask('roast', None)))
            thread.start()
            thread.join()
            self.assertIn('did not answer', answers[0])
        app.processEvents()             # the late command is not carried out
        self.assertIsNone(self.s._until)

    def test_only_a_station_takes_commands(self):
        self.server.start(roasters.phone_settings()[1], 0, '127.0.0.1')
        self.assertEqual(self.web('do', b'{"do":"roast"}')[0], 404)
        self.assertEqual(self.web('recipes')[0], 404)


@unittest.skipIf(pty is None, 'needs a pseudo terminal')
class TestFinder(Home):
    def board(self):
        master, slave = pty.openpty()
        tty.setraw(slave)
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        return master, os.ttyname(slave)

    def wait(self, condition):
        end = time.monotonic() + 6
        while not condition():
            self.assertLess(time.monotonic(), end, 'timed out')
            time.sleep(.02)

    def test_finds_the_right_board(self):
        other, other_port = self.board()
        ours, our_port = self.board()
        there = [(other_port, 'x'), (our_port, 'x')]
        end = threading.Event()
        said = [b'Openroast 100.00\r\n']

        def talk():
            while not end.is_set():
                os.write(other, b'55.50\r\n')
                os.write(ours, said[0])
                time.sleep(.05)
        thread = threading.Thread(target=talk, daemon=True)
        with mock.patch.object(thermometer, 'ports', lambda: there), \
                mock.patch.object(thermometer, 'SILENT', .5), \
                mock.patch.object(thermometer, 'STALE', .4), \
                mock.patch.object(thermometer, 'RETRY', .05):
            probe = thermometer.Finder()
            self.addCleanup(probe.stop)
            thread.start()
            probe.find()
            self.wait(lambda: probe.temp == 212)
            self.assertFalse(probe.active)
            probe.follow(roasting=True)         # not in the middle of one
            self.assertFalse(probe.active)
            probe.follow(roasting=False)
            self.assertTrue(probe.active)
            said[0] = b'# Openroast: no thermocouple\r\n'
            self.wait(lambda: probe.temp is None)
            self.assertTrue(probe.found)
            probe.follow(roasting=True)
            self.assertTrue(probe.active)       # a gap, not another sensor
            probe.follow(roasting=False)
            self.assertFalse(probe.active)
            said[0] = b'Openroast 20.25\r\n'
            self.wait(lambda: probe.temp == 68.5)
            self.assertFalse(probe.two)
            said[0] = b'Openroast 20.25 30.00\r\n'
            self.wait(lambda: probe.second == 86)
            probe.follow(roasting=True)         # not in the middle of one
            self.assertFalse(probe.two)
            probe.follow(roasting=False)
            self.assertTrue(probe.two)
            said[0] = b'Openroast 0.00 30.00\r\n'
            self.wait(lambda: probe.temp is None)
            self.assertEqual(probe.second, 86)  # never taken for the beans
            there.remove((our_port, 'x'))
            said[0] = b'\r\n'
            self.wait(lambda: not probe.found)
            there.append((our_port, 'x'))       # plugged in again
            said[0] = b'Openroast 21.00\r\n'
            self.wait(lambda: probe.temp == 69.8)
            end.set()
            thread.join()

    def test_two_boards(self):
        """The beans on one, the air on the other, in either port."""
        boards = [self.board(), self.board()]
        there = [(port, 'x') for _, port in boards]
        end = threading.Event()
        said = [b'Openroast 0.00 30.00\r\n', b'Openroast 20.25\r\n']

        def talk():
            while not end.is_set():
                for (board, _), line in zip(boards, said):
                    os.write(board, line)
                time.sleep(.05)
        thread = threading.Thread(target=talk, daemon=True)
        with mock.patch.object(thermometer, 'ports', lambda: there), \
                mock.patch.object(thermometer, 'STALE', .4), \
                mock.patch.object(thermometer, 'RETRY', .05):
            probe = thermometer.Finder()
            self.addCleanup(probe.stop)
            thread.start()
            probe.find()
            self.wait(lambda: (probe.temp, probe.second) == (68.5, 86))
            probe.follow(roasting=False)
            self.assertTrue(probe.active and probe.two)
            said.reverse()                      # the plugs changed places
            time.sleep(.5)
            self.assertEqual((probe.temp, probe.second), (68.5, 86))
            said[1] = b'\r\n'                   # the air is gone, not the beans
            self.wait(lambda: probe.second is None)
            self.assertEqual(probe.temp, 68.5)
            end.set()
            thread.join()


class TestTwoProbes(unittest.TestCase):
    def test_lines(self):
        for line, first, second in (
                ('Openroast 100.00 120.00', 212, 248),
                ('Openroast 100.00', 212, None),
                ('Openroast 0.00 120.00', None, 248),
                ('100.00 120.00', 212, None),
                ('# Openroast: no thermocouple', None, None)):
            self.assertEqual(thermometer.parse(line, True), first)
            self.assertEqual(thermometer.parse_second(line, True), second)


class TestKeys(Home):
    def test_reads_a_keyboard(self):
        path = os.path.join(self.home, 'usb-pad-event-kbd')
        os.mkfifo(path)
        writer = os.open(path, os.O_RDWR)
        pressed = []
        reader = keys.Keys(pressed.append,
                           os.path.join(self.home, 'usb-*event*'))
        reader.LOOK = 0.05
        reader.start()
        self.addCleanup(reader.stop)

        def wait(condition):
            end = time.time() + 5
            while not condition():
                self.assertLess(time.time(), end)
                time.sleep(.01)
        wait(lambda: reader.present)
        # held down, let go, a mouse button, something else, half an event
        os.write(writer, event() + event(2) * 3 + event(0) +
                 event(code=0x110) + event(code=29) + event(kind=4) + event()[:10])
        os.write(writer, event()[10:])
        wait(lambda: len(pressed) == 2)
        time.sleep(.1)
        self.assertEqual(len(pressed), 2)
        # The knob of a pad is a device of its own, and alone not enough.
        knob = os.path.join(self.home, 'usb-pad-event-if01')
        os.mkfifo(knob)
        turned = os.open(knob, os.O_RDWR)
        self.addCleanup(os.close, turned)
        wait(lambda: len(reader._files) == 2)
        os.write(turned, event(code=115))
        wait(lambda: pressed[-1] == 115)
        os.remove(path)
        os.close(writer)
        wait(lambda: not reader.present)
