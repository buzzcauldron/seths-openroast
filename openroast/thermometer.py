# -*- coding: utf-8 -*-
# Released under GPLv3
"""A second thermometer, built by the user, on a USB serial port.

Understood is any board that sends lines of text at 115200 baud:

* one temperature per line, such as "412.5" or "BT=412.5"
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


class Thermometer(object):
    def __init__(self):
        self.port = None
        self._thread = self._stop = None
        self._reading = (None, 0)       # temperature, time

    @property
    def active(self):
        return self.port is not None

    @property
    def temp(self):
        """deg F, or None without a recent reading."""
        temp, at = self._reading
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
        self._reading = (None, 0)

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
                temp = None if first else parse(
                    line.decode('ascii', 'replace'), celsius)
                first = False
                if temp is not None:
                    self._reading = (temp, time.monotonic())

    def _run_simulated(self, stop, source):
        temp = 75.0
        while not stop.is_set():
            temp += (source() - 15 - temp) * 0.04
            self._reading = (round(temp, 1), time.monotonic())
            stop.wait(0.5)


class Finder(Thermometer):
    """Finds the board of arduino/thermometer by itself, on any port.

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
        while not stop.is_set():
            try:
                for port, _ in ports():
                    if stop.is_set():
                        return
                    self._try(stop, port)
            except Exception:           # it is looked for again
                logging.exception('looking for the thermometer failed')
            stop.wait(RETRY)

    def _try(self, stop, port):
        """Returns when the board is gone, or was none."""
        self._silent_at = time.monotonic() + SILENT
        try:
            with serial.Serial(port, 115200, timeout=0.5,
                               write_timeout=1) as link:
                self._read(stop, link, True)
        except (OSError, ValueError) as error:
            logging.info('%s: %s', port, error)

    def _read(self, stop, link, celsius):
        rest = b''
        while not stop.is_set():
            if time.monotonic() > self._silent_at:
                raise OSError('not the thermometer, or it went silent')
            rest += link.read(max(1, link.in_waiting))
            *lines, rest = re.split(rb'[\r\n]+', rest)
            rest = rest[-200:]
            for line in lines:
                self._heard(line.decode('ascii', 'replace'))

    def _heard(self, line):
        if NAME not in line:
            return                      # another board, or half a line
        now = time.monotonic()
        self._known, self._silent_at = now, now + SILENT
        temp = (parse(line, True) if re.fullmatch(
            NAME + r' -?\d+\.\d\d', line.strip()) else None)
        if temp is not None:
            self._reading = (temp, now)
