# -*- coding: utf-8 -*-
"""The help with the macOS driver for the SR700."""
import types
import unittest
from unittest import mock

from openroast import driver
from tests.test_roasttab import app  # noqa: F401  (Qt needs it)

DEVICE = """+-o Root  <class IORegistryEntry>
  +-o USB Serial@01100000  <class IOUSBHostDevice>
      "idProduct" = %d
      "idVendor" = 6790
  +-o Hub@2  <class IOUSBHostDevice>
      "idProduct" = 21795
      "idVendor" = 1
"""
LINE = '\t*\t%s\tcn.wch.CH34xVCPDriver (1.0/1)\tcn.wch.CH34xVCPDriver\t[%s]'


class TestDriver(unittest.TestCase):
    def test_finds_the_chip(self):
        self.assertTrue(driver.plugged_in(DEVICE % 21795))
        self.assertFalse(driver.plugged_in(DEVICE % 29987))
        self.assertFalse(driver.plugged_in(''))

    def test_state(self):
        for text, state in (
                ('', driver.NEEDED),
                (LINE % (driver.MAKER, 'activated waiting for user'),
                 driver.WAITING),
                (LINE % (driver.MAKER, 'activated enabled'), driver.REPLUG),
                (LINE % ('SOMEONE', 'activated enabled'), driver.NEEDED),
                (LINE % (driver.MAKER, 'terminated waiting to uninstall on '
                                       'reboot'), driver.NEEDED)):
            self.assertEqual(driver.state_of(text), state, text)

    def test_nothing_to_do_with_a_port(self):
        port = types.SimpleNamespace(vid=driver.VENDOR, pid=driver.PRODUCT)
        with mock.patch.object(driver.list_ports, 'comports',
                               return_value=[port]), \
                mock.patch.object(driver, '_run') as run:
            self.assertEqual(driver.look(), driver.NOTHING)
        run.assert_not_called()

    def test_a_wrong_signature_is_refused(self):
        for bad in ('codesign', 'spctl'):
            def run(command, *_args, **_more):
                return types.SimpleNamespace(returncode=int(bad in command))
            with mock.patch.object(driver, '_run', run):
                self.assertRaises(ValueError, driver.check, 'x.app')

    def test_offers_each_step_once(self):
        connected = [False]
        helper = driver.Helper(None, lambda: connected[0])
        with mock.patch.object(driver.QtWidgets, 'QMessageBox') as box:
            helper._offer(driver.NEEDED)
            self.assertEqual(box.call_count, 0)     # may only be coming up
            for _ in range(4):
                helper._offer(driver.NEEDED)
            self.assertEqual(box.call_count, 1)
            for _ in range(4):
                helper._offer(driver.WAITING)
            self.assertEqual(box.call_count, 2)
            helper._offer(driver.NOTHING)
            self.assertIsNone(helper.box)
            connected[0] = True
            for _ in range(3):
                helper._offer(driver.REPLUG)
            self.assertEqual(box.call_count, 2)

    def test_looking_never_raises(self):
        helper = driver.Helper(None, lambda: False)
        with mock.patch.object(driver, 'look', side_effect=OSError('no')), \
                mock.patch.object(driver.threading, 'Thread') as thread, \
                mock.patch.object(driver.logging, 'exception') as log:
            helper.look()
            thread.call_args[1]['target']()
        self.assertFalse(helper._busy)
        log.assert_called_once()
