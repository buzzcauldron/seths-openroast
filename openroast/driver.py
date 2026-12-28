# -*- coding: utf-8 -*-
# Released under GPLv3
"""Helps with the macOS driver for the SR700's USB chip.

macOS has none for the CH341 with this number. If the roaster is plugged in and
has no serial port, Openroast offers to fetch the driver of the chip's maker and
to open its installer. It has to be signed by that maker and accepted by macOS.
Only the user can allow it, in System Settings.
"""
import logging
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading

from serial.tools import list_ports

from openroast.qt import QtCore, QtWidgets

VENDOR, PRODUCT = 0x1A86, 0x5523
URL = ('https://raw.githubusercontent.com/WCHSoftGroup/ch34xser_macos/'
       'main/CH34xVCPDriver.dmg')
PAGE = 'https://github.com/WCHSoftGroup/ch34xser_macos'
APP = '/Applications/CH34xVCPDriver.app'
BUNDLE = 'cn.wch.CH34xVCPDriver'
MAKER = '5JZGQTGU4W'            # Nanjing Qinheng Microelectronics (WCH)
MAX_SIZE = '50000000'
SETTINGS = 'x-apple.systempreferences:com.apple.LoginItems-Settings.extension'
EVERY = 5000                    # ms
NOTHING, NEEDED, WAITING, REPLUG = 'nothing', 'needed', 'waiting', 'replug'


def _run(*command, timeout=20):
    return subprocess.run(command, capture_output=True, text=True,
                          errors='replace', timeout=timeout)


def plugged_in(listing):
    """If the output of ioreg has the roaster's chip."""
    for device in re.split(r'\+-o ', listing):
        if (re.search(r'"idVendor" = %d\b' % VENDOR, device) and
                re.search(r'"idProduct" = %d\b' % PRODUCT, device)):
            return True
    return False


def state_of(extensions):
    """From the output of systemextensionsctl list."""
    lines = [line for line in extensions.splitlines()
             if BUNDLE in line and MAKER in line]
    if any('activated enabled' in line for line in lines):
        return REPLUG
    if any('waiting for user' in line for line in lines):
        return WAITING
    return NEEDED


def look():
    """What is missing for the roaster to get a serial port."""
    if any((p.vid, p.pid) == (VENDOR, PRODUCT) for p in list_ports.comports()):
        return NOTHING
    if not plugged_in(_run('/usr/sbin/ioreg', '-p', 'IOUSB', '-l', '-w0').stdout):
        return NOTHING
    return state_of(_run('/usr/bin/systemextensionsctl', 'list').stdout)


def check(app):
    """Raise ValueError unless the app is from the maker of the chip."""
    rule = ('=identifier "%s" and anchor apple generic and '
            'certificate leaf[subject.OU] = "%s"' % (BUNDLE, MAKER))
    if (_run('/usr/bin/codesign', '--verify', '--deep', '--strict', '-R', rule,
             app, timeout=60).returncode or
            _run('/usr/sbin/spctl', '-a', app, timeout=60).returncode):
        raise ValueError('The driver is not signed as expected.')


def fetch(url=URL, target=APP):
    """Download the driver's installer, check it and put it in place."""
    work = tempfile.mkdtemp(prefix='openroast-driver-')
    image, mount = os.path.join(work, 'driver.dmg'), os.path.join(work, 'mount')
    try:
        # The Python in the package has no certificates; curl uses those of macOS.
        if _run('/usr/bin/curl', '-fsSL', '--proto', '=https',
                '--proto-redir', '=https', '--max-filesize', MAX_SIZE,
                '--connect-timeout', '20', '-o', image, url,
                timeout=300).returncode:
            raise ValueError('The download failed.')
        os.mkdir(mount)
        if _run('/usr/bin/hdiutil', 'attach', '-readonly', '-nobrowse',
                '-mountpoint', mount, image, timeout=120).returncode:
            raise ValueError('The download is damaged.')
        try:
            source = os.path.join(mount, os.path.basename(APP))
            check(source)
            if _run('/usr/bin/ditto', source, target, timeout=120).returncode:
                raise ValueError('It could not be copied to Applications.')
        finally:
            _run('/usr/bin/hdiutil', 'detach', '-force', mount, timeout=60)
        check(target)
    finally:
        # Not into the image, should it still be open.
        if not os.path.ismount(mount):
            shutil.rmtree(work, ignore_errors=True)


def set_up():
    if not os.path.isdir(APP):
        fetch()
    check(APP)
    subprocess.run(['/usr/bin/open', APP], check=True, timeout=30)


TEXTS = {
    NEEDED: ('Your roaster is plugged in, but macOS has no driver for its USB '
             'chip.\n\nOpenroast can download the driver of the chip\'s maker, '
             'WCH, check its signature and open it. Then click Install there, '
             'and allow it in System Settings.', 'Get the driver'),
    WAITING: ('The driver for your roaster is installed. macOS now needs your '
              'permission.\n\nIn System Settings, under General, Login Items & '
              'Extensions, Driver Extensions, turn on CH34xVCPDriver.',
              'Open System Settings'),
    REPLUG: ('The driver is ready, but the roaster has no connection yet.\n\n'
             'Unplug its USB cable and plug it in again.', None),
}


class Helper(QtCore.QObject):
    """Looks while no roaster is connected, and offers each step once."""
    found = QtCore.pyqtSignal(str) if hasattr(
        QtCore, 'pyqtSignal') else QtCore.Signal(str)
    failed = QtCore.pyqtSignal(str) if hasattr(
        QtCore, 'pyqtSignal') else QtCore.Signal(str)

    def __init__(self, window, connected):
        super(Helper, self).__init__(window)
        self.window, self.connected = window, connected
        self.box, self._told, self._busy, self._twice = None, set(), False, None
        self.found.connect(self._offer)
        self.failed.connect(self._complain)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.look)

    def start(self):
        if platform.system() == 'Darwin':
            self.timer.start(EVERY)

    def look(self):
        if self.connected():
            self._close()
        elif not self._busy:
            self._work(lambda: self.found.emit(look()))

    def _work(self, action):
        self._busy = True

        def run():
            try:
                action()
            except Exception as error:
                logging.exception('driver')
                self._emit(self.failed, str(error))
            finally:
                self._busy = False
        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _emit(signal, value):
        try:
            signal.emit(value)
        except RuntimeError:        # the window is closed
            pass

    def _close(self):
        if self.box is not None:
            self.box.close()
            self.box = None

    def _offer(self, state):
        # A port can take some seconds to come up: only what is seen twice.
        before, self._twice = self._twice, state
        if state == NOTHING:
            self._close()
            return
        if state != before or state in self._told or self.connected():
            return
        self._close()
        self._told.add(state)
        text, action = TEXTS[state]
        self.box = box = QtWidgets.QMessageBox(self.window)
        box.setWindowTitle('SR700 driver')
        box.setText(text)
        roles = QtWidgets.QMessageBox.ButtonRole
        if action:
            button = box.addButton(action, roles.AcceptRole)
            button.clicked.connect(lambda _checked=False: self.act(state))
            box.addButton('Not now', roles.RejectRole)
        box.setModal(False)
        box.show()

    def act(self, state):
        if state == WAITING:
            self._work(lambda: _run('/usr/bin/open', SETTINGS))
        else:
            self._work(set_up)

    def _complain(self, error):
        # Looking can fail without a word. Setting up was asked for.
        if NEEDED in self._told and 'failed' not in self._told:
            self._told.add('failed')
            QtWidgets.QMessageBox.warning(
                self.window, 'SR700 driver', 'The driver could not be set up. '
                '%s\n\nIt can be downloaded from %s' % (error, PAGE))
