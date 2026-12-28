# -*- coding: utf-8 -*-
import hashlib
import json
import os
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from tests.test_roasttab import app
from openroast import updater
from openroast.qt import QtWidgets
from openroast.version import __version__


def release(tag, digest='sha256:aa', name='pkg', **more):
    return dict(dict(tag_name=tag, assets=[dict(
        name=name, digest=digest, browser_download_url='u', size=5)]), **more)


class Versions(unittest.TestCase):
    def test_order(self):
        tags = ['v1.9.0', 'v2.0.0-alpha', 'v2.0.0-beta.2', 'v2.0.0-beta.10',
                'v2.0.0', 'v2.0.1-beta.1', 'v2.0.1', 'v2.10.0']
        keys = [updater.version_key(t) for t in tags]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(set(map(str, keys))), len(keys))
        for bad in ('', 'latest', 'v1.2', 'v1.2.0rc1'):
            self.assertIsNone(updater.version_key(bad))
        self.assertIsNotNone(updater.version_key(__version__))

    def find(self, current, *releases):
        found = updater.find_update(releases, current, 'pkg')
        return found and found['version']

    def test_choice(self):
        self.assertEqual(self.find('1.0.0-beta.1', release('v1.0.0-beta.2'),
                                   release('v1.0.0-beta.3', prerelease=True)),
                         '1.0.0-beta.3')
        self.assertIsNone(self.find('1.0.0', release('v1.1.0-beta.1',
                                                     prerelease=True)))
        self.assertIsNone(self.find('1.0.0', release('v1.0.0'),
                                    release('v0.9.0')))
        self.assertIsNone(self.find('1.0.0', release('v2.0.0', draft=True),
                                    release('v2.0.0', digest=None),
                                    release('v2.0.0', name='other'),
                                    release('v2.0.0', digest='md5:aa'),
                                    dict(tag_name='v3.0.0')))


@unittest.skipIf(sys.platform == 'win32', 'no packages for Windows')
class Install(unittest.TestCase):
    """With shell scripts as programs."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = os.path.realpath(folder.name)
        self.target = os.path.join(self.root, 'apps', 'Openroast')
        self.write(self.target, 'echo old')

    def write(self, folder, script):
        os.makedirs(folder)
        path = os.path.join(folder, 'openroast')
        with open(path, 'w') as f:
            f.write('#!/bin/sh\n' + script + '\n')
        os.chmod(path, 0o755)

    def package(self, script):
        source = os.path.join(self.root, 'new', 'Openroast')
        self.write(source, script)
        archive = os.path.join(self.root, 'pkg.tar.gz')
        with tarfile.open(archive, 'w:gz') as tar:
            tar.add(source, 'Openroast')
        with open(archive, 'rb') as f:
            return archive, hashlib.sha256(f.read()).hexdigest()

    def content(self):
        with open(os.path.join(self.target, 'openroast')) as f:
            return f.read()

    def test_good(self):
        archive, digest = self.package('echo Openroast 2.0.0 works')
        updater.install(archive, digest, self.target, '2.0.0')
        self.assertIn('2.0.0', self.content())
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.target))),
                         ['Openroast', 'Openroast.old'])

    def refused(self, script, digest=None, version='2.0.0'):
        archive, real = self.package(script)
        with self.assertRaises(ValueError):
            updater.install(archive, digest or real, self.target, version)
        self.assertIn('old', self.content())
        self.assertEqual(os.listdir(os.path.dirname(self.target)),
                         ['Openroast'])

    def test_damaged(self):
        self.refused('echo Openroast 2.0.0 works', digest='00')

    def test_does_not_start(self):
        self.refused('echo Openroast 2.0.0 works; exit 1')

    def test_is_another_version(self):
        self.refused('echo Openroast 1.0.0 works')

    def test_the_old_one_comes_back_if_swapping_fails(self):
        archive, digest = self.package('echo Openroast 2.0.0 works')
        rename, calls = os.rename, []

        def second_fails(a, b):
            calls.append(a)
            if len(calls) == 2:
                raise OSError('no')
            rename(a, b)
        with mock.patch('os.rename', second_fails), self.assertRaises(OSError):
            updater.install(archive, digest, self.target, '2.0.0')
        self.assertIn('old', self.content())


class Asking(unittest.TestCase):
    def setUp(self):
        test = self
        self.body = b'[]'

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(test.body)

            def log_message(self, *_):
                pass
        server = HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.busy = False
        self.window = QtWidgets.QWidget()
        self.updater = updater.Updater(self.window, lambda: self.busy)
        for name, value in (
                ('RELEASES', 'http://127.0.0.1:%d/' % server.server_port),
                ('asset_name', lambda: 'pkg')):
            patch = mock.patch.object(updater, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def look(self, quiet):
        """Returns what the user gets to see: (offered, message)."""
        with mock.patch.object(self.updater, '_offer') as offer, \
                mock.patch.object(self.updater, '_tell') as tell:
            self.updater.look(quiet)
            end = time.monotonic() + 5
            while self.updater._working and time.monotonic() < end:
                app.processEvents()
        self.assertFalse(self.updater._working)
        return offer.called, tell.called

    def test_answers(self):
        self.assertEqual(self.look(True), (False, False))
        self.assertEqual(self.look(False), (False, True))
        self.body = json.dumps([release('v99.0.0')]).encode()
        self.assertEqual(self.look(True), (True, False))
        self.busy = True            # a roast has begun in the meantime
        self.assertEqual(self.look(True), (False, False))
        self.busy = False
        for self.body in (b'<html>', b'{"message": "limit"}', b'[1]'):
            self.assertEqual(self.look(True), (False, False))
            self.assertEqual(self.look(False), (False, True))


if __name__ == '__main__':
    unittest.main()
