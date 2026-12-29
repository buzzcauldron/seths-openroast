# -*- coding: utf-8 -*-
# Released under GPLv3
"""The keys of a roasting computer: any USB keyboard or key pad.

They are read from Linux itself. So they work without a window or a screen,
and whatever they were made to type. The turns of a knob are keys as well.
"""
import glob
import logging
import os
import select
import struct
import threading
import time

try:
    import fcntl
except ImportError:         # Windows, where this is not used
    fcntl = None

USB_KEYBOARDS = os.environ.get('OPENROAST_KEYS',
                               '/dev/input/by-id/usb-*event*')
KEYBOARD = 'event-kbd'  # what the name of one ends with; a knob can be apart
EVENT = struct.Struct('llHHi')          # time (2), type, code, value
KEY, PRESSED, FIRST_MOUSE_BUTTON = 1, 1, 0x100
# Control, Shift, Alt and Meta: pressed along with the key that counts.
MODIFIERS = (29, 42, 54, 56, 97, 100, 125, 126)
GRAB = 0x40044590                       # EVIOCGRAB


class Keys(object):
    LOOK = 1.0              # seconds between looks for new keyboards

    def __init__(self, pressed, pattern=USB_KEYBOARDS):
        """pressed(code) is called from a thread of its own."""
        self._pressed, self._pattern = pressed, pattern
        self._files, self._rest = {}, {}
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._end.set()
        if self._thread.is_alive():
            self._thread.join(3)

    @property
    def present(self):
        return any(path.endswith(KEYBOARD) for path in self._files)

    def _look(self):
        for path in glob.glob(self._pattern):
            if path in self._files:
                continue
            try:
                found = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as error:
                logging.warning('the key cannot be read: %s', error)
                continue
            try:                # only for us, not for a login on the screen
                fcntl.ioctl(found, GRAB, 1)
            except (OSError, AttributeError):
                logging.info('%s is shared', path)
            self._files = dict(self._files, **{path: found})
            self._rest[path] = b''

    def _forget(self, path):
        files = dict(self._files)
        os.close(files.pop(path))
        self._files = files

    def _read(self, path):
        try:
            data = os.read(self._files[path], EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            data = b''
        if not data:                    # unplugged
            self._forget(path)
            return
        data = self._rest[path] + data
        whole = len(data) - len(data) % EVENT.size
        self._rest[path] = data[whole:]
        for _, _, kind, code, value in EVENT.iter_unpack(data[:whole]):
            # Holding it down repeats with another value.
            if (kind == KEY and value == PRESSED and code not in MODIFIERS and
                    not FIRST_MOUSE_BUTTON <= code < FIRST_MOUSE_BUTTON + 0x20):
                try:
                    self._pressed(code)
                except Exception:
                    logging.exception('the key did not work')

    def _run(self):
        looked = float('-inf')
        while not self._end.is_set():
            try:
                if time.monotonic() - looked > self.LOOK:
                    looked = time.monotonic()
                    self._look()
                paths = {f: path for path, f in self._files.items()}
                if not paths:
                    self._end.wait(0.2)
                    continue
                for f in select.select(list(paths), [], [], 0.2)[0]:
                    self._read(paths[f])
            except Exception:           # it must not end during a roast
                logging.exception('reading the key failed')
                self._end.wait(0.5)
        for path in list(self._files):
            self._forget(path)
