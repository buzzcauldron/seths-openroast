# -*- coding: utf-8 -*-
# Released under GPLv3
"""Keeps the computer awake during a roast: asleep, it could not end it.

Only on macOS so far. Closing the lid can still put it to sleep.
"""
import logging
import os
import subprocess
import sys


class Awake(object):
    def __init__(self):
        self._process = None

    def keep(self, on):
        if sys.platform != 'darwin':
            return
        running = self._process is not None and self._process.poll() is None
        if on and not running:
            try:
                # It ends with this program, whatever happens.
                self._process = subprocess.Popen(
                    ['/usr/bin/caffeinate', '-i', '-d', '-w',
                     str(os.getpid())],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL)
            except OSError:
                logging.exception('the computer may go to sleep')
        elif running and not on:
            self._process.terminate()
            self._process.wait()
            self._process = None
