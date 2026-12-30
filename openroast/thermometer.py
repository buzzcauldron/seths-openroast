# -*- coding: utf-8 -*-
# Released under GPLv3
"""A second thermometer, built by the user, on a USB serial port.

Understood is any board that sends lines of text at 115200 baud:

* one temperature per line, such as "412.5" or "BT=412.5"
* the line of arduino/thermometer, "Openroast 210.25" or, with a second probe
  that is in the air, "Openroast 210.25 245.50"
* the answer of a TC4 board to READ: "ambient,channel 1,channel 2,..."; the
  first channel is used

It is for the graph, the alarms and the saved roasts only. It never controls
the heat: a probe that slipped out of the beans would ask for more and more.
"""
import logging
import re
import threading
import time

import serial
from serial.tools import list_ports

ROASTER = (0x1A86, 0x5523)      # the SR700, not to be opened here
SIMULATED = 'simulated'
STALE = 5                       # seconds until a reading is too old
RETRY = 2
NAME = 'Openroast'              # what the board of arduino/thermometer sends
SILENT = 8                      # seconds; a board begins after some two
_NUMBER = re.compile(r'(?<![\w.])-?\d+(?:\.\d+)?')


def ports():
    """[(device, description)] of the USB serial ports that may be one."""
    return [(p.device, '%s (%s)' % (p.device, p.description))
            for p in list_ports.comports()
            if p.vid is not None and (p.vid, p.pid) != ROASTER]


def is_roaster(device):
    return any(p.device == device and (p.vid, p.pid) == ROASTER
               for p in list_ports.comports())


def parse(line, celsius=False):
    """The temperature in deg F in a line, or None."""
    if line.lstrip().startswith('#'):
        return None
    numbers = [float(n) for n in _NUMBER.findall(line)]
    if not numbers:
        return None
    temp = numbers[1] if len(numbers) > 2 else numbers[0]
    if celsius:
        temp = temp * 9 / 5 + 32
    # A missing probe is often reported as 0 or as a huge number.
    return round(temp, 1) if 33 <= temp <= 700 else None


def parse_second(line, celsius=False):
    """Of the second probe on our own board, or None."""
    found = re.fullmatch(NAME + r' -?\d+\.\d\d (-?\d+\.\d\d)', line.strip())
    return parse(found.group(1), celsius) if found else None


class Thermometer(object):
    two = False                 # is a second probe in use?

    def __init__(self):
        self.port = None
        self._thread = self._stop = None
        self._reading = (None, 0)       # temperature, time
        self._second = (None, 0)

    @property
    def active(self):
        return self.port is not None

    @property
    def temp(self):
        """deg F, or None without a recent reading."""
        return self._recent(self._reading)

    @property
    def second(self):
        """The same of the second probe."""
        return self._recent(self._second)

    @staticmethod
    def _recent(reading):
        temp, at = reading
        return temp if time.monotonic() - at < STALE else None

    def start(self, port, celsius=False, simulate=None):
        """simulate returns the temperature a simulated probe follows."""
        self.stop()
        self.port, self._stop = port, threading.Event()
        if port == SIMULATED:
            target, args = self._run_simulated, (self._stop, simulate)
        else:
            target, args = self._run, (self._stop, port, celsius)
        self._thread = threading.Thread(target=target, args=args, daemon=True)
        self._thread.start()

    def stop(self):
        if self._thread is not None:
            self._stop.set()
            self._thread.join(3)
        self.port = self._thread = None
        self._reading = self._second = (None, 0)
        self.two = False

    def _run(self, stop, port, celsius):
        reported = False
        while not stop.is_set():
            try:
                # It may have been plugged in where the thermometer was.
                if is_roaster(port):
                    raise OSError('%s is the roaster' % port)
                with serial.Serial(port, 115200, timeout=0.5,
                                   write_timeout=1) as link:
                    reported = False
                    self._read(stop, link, celsius)
            except (OSError, ValueError) as error:  # also SerialException
                if not reported:
                    logging.error('second thermometer: %s', error)
                reported = True
            stop.wait(RETRY)

    def _read(self, stop, link, celsius):
        rest, asked, first = b'', 0, True
        while not stop.is_set():
            if time.monotonic() - asked >= 1:
                asked = time.monotonic()
                link.write(b'READ\n')       # boards that just send ignore it
            rest += link.read(max(1, link.in_waiting))
            *lines, rest = re.split(rb'[\r\n]+', rest)
            rest = rest[-200:]
            for line in lines:
                # Reading may have begun in the middle of the first line.
                line = '' if first else line.decode('ascii', 'replace')
                temp, second = parse(line, celsius), parse_second(line, celsius)
                first = False
                if second is not None:
                    self._second, self.two = (second, time.monotonic()), True
                if temp is not None:
                    self._reading = (temp, time.monotonic())

    def _run_simulated(self, stop, source):
        temp = 75.0
        while not stop.is_set():
            temp += (source() - 15 - temp) * 0.04
            self._reading = (round(temp, 1), time.monotonic())
            stop.wait(0.5)


class Finder(Thermometer):
    """Finds the board of arduino/thermometer by itself, on any port. There may
    be two, one with its probe on the pin for the beans, one on that for the
    air: each names its own.

    Between roasts it is used if it has a reading. In a roast that stays as it
    was: a curve that goes from one sensor to the other means nothing.
    """
    def __init__(self):
        super(Finder, self).__init__()
        self._used = False
        self._known = float('-inf')     # when the board was last heard

    @property
    def active(self):
        return self._used

    @property
    def found(self):
        """Is the board there, with or without a probe?"""
        return time.monotonic() - self._known < STALE

    def follow(self, roasting):
        """Call it every second."""
        if not roasting:
            self._used = self.temp is not None
            self.two = self._used and self.second is not None

    def find(self):
        self.stop()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._search, args=(self._stop,), daemon=True)
        self._thread.start()

    def stop(self):
        super(Finder, self).stop()
        self._used, self._known = False, float('-inf')

    def _search(self, stop):
        """Listens to every port at once: the beans and the air may each have
        a board of their own."""
        listening = {}
        while not stop.is_set():
            try:
                for port, _ in ports():
                    if port in listening and listening[port].is_alive():
                        continue
                    listening[port] = threading.Thread(
                        target=self._try, args=(stop, port), daemon=True)
                    listening[port].start()
            except Exception:           # it is looked for again
                logging.exception('looking for the thermometer failed')
            stop.wait(RETRY)
        for thread in listening.values():
            thread.join(2)

    def _try(self, stop, port):
        """Returns when the board is gone, or was none."""
        try:
            with serial.Serial(port, 115200, timeout=0.5,
                               write_timeout=1) as link:
                self._read(stop, link, True)
        except (OSError, ValueError) as error:
            logging.info('%s: %s', port, error)

    def _read(self, stop, link, celsius):
        rest, silent_at = b'', time.monotonic() + SILENT
        while not stop.is_set():
            if time.monotonic() > silent_at:
                raise OSError('not the thermometer, or it went silent')
            rest += link.read(max(1, link.in_waiting))
            *lines, rest = re.split(rb'[\r\n]+', rest)
            rest = rest[-200:]
            for line in lines:
                if self._heard(line.decode('ascii', 'replace')):
                    silent_at = time.monotonic() + SILENT

    def _heard(self, line):
        """Is it a line of our board?"""
        if NAME not in line:
            return False                # another board, or half a line
        now = self._known = time.monotonic()
        temp = (parse(line, True) if re.fullmatch(
            NAME + r'( -?\d+\.\d\d){1,2}', line.strip()) else None)
        second = parse_second(line, True)
        if second is not None:
            self._second = (second, now)
        if temp is not None:
            self._reading = (temp, now)
        return True
