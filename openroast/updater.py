# -*- coding: utf-8 -*-
# Released under GPLv3
"""Updates the packaged app from the releases on GitHub.

Looking for an update happens by itself, installing one only when the user
agrees, and never during a roast. The new version has to match the checksum
GitHub gives for it and to pass its own self-test before it replaces the old
one. The old one stays next to it until the new one has started.
"""
import hashlib
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading

from openroast import roasters
from openroast.qt import QtCore, QtGui, QtNetwork, QtWidgets
from openroast.version import __version__

REPOSITORY = 'buzzcauldron/seths-openroast'
RELEASES = 'https://api.github.com/repos/%s/releases?per_page=20' % REPOSITORY
PAGE = 'https://github.com/%s/releases' % REPOSITORY
MAX_SIZE = 600e6
OLD = '.old'


def version_key(text):
    """Sort key for versions such as v2.1.0-beta.4. None if it is no version."""
    match = re.fullmatch(r'v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?', text)
    if not match:
        return None
    # A prerelease comes before the release, numbers in it count as numbers.
    parts = [(0, int(p), '') if p.isdigit() else (1, 0, p)
             for p in (match.group(4) or '').split('.') if p]
    return tuple(int(n) for n in match.groups()[:3]), not parts, parts


def asset_name():
    system = {'Darwin': 'macos', 'Linux': 'linux'}.get(platform.system())
    machine = {'aarch64': 'arm64', 'AMD64': 'x86_64'}.get(
        platform.machine(), platform.machine())
    return 'Openroast-%s-%s.%s' % (system, machine,
                                   'zip' if system == 'macos' else 'tar.gz')


def find_update(releases, current=__version__, name=None):
    """The newest later release with a package for this computer, or None:
    {'version', 'url', 'sha256', 'size', 'notes'}. Prereleases are offered only
    to those who already use one."""
    name = name or asset_name()
    mine, best = version_key(current), None
    for release in releases:
        key = version_key(release.get('tag_name') or '')
        if (key is None or key <= mine or release.get('draft') or
                release.get('prerelease') and mine[1] or
                best and key <= best[0]):
            continue
        for asset in release.get('assets') or []:
            kind, _, digest = (asset.get('digest') or '').partition(':')
            if asset.get('name') == name and kind == 'sha256' and digest:
                best = key, dict(
                    version=release['tag_name'].lstrip('v'), sha256=digest,
                    url=asset['browser_download_url'], size=asset['size'],
                    notes=release.get('body') or '')
    return best and best[1]


def installed_at():
    """The folder or .app this runs from, or None if it is not packaged."""
    if not getattr(sys, 'frozen', False):
        return None
    path = os.path.dirname(os.path.realpath(sys.executable))
    if platform.system() == 'Darwin':
        path = os.path.dirname(os.path.dirname(path))   # x.app/Contents/MacOS
        return path if path.endswith('.app') else None
    return path


def why_not(target):
    """Why the app cannot replace itself, or None."""
    if '/AppTranslocation/' in target:
        return 'Move Openroast to the Applications folder and open it there.'
    if not os.access(os.path.dirname(target), os.W_OK):
        return 'Openroast may not change %s.' % os.path.dirname(target)
    return None


def program(target):
    if target.endswith('.app'):
        return os.path.join(target, 'Contents', 'MacOS', 'openroast')
    return os.path.join(target, 'openroast')


def environment():
    """Without what the packaging tool leaves there for this process."""
    return {k: v for k, v in os.environ.items()
            if not k.startswith(('_PYI', '_MEI'))}


def install(archive, sha256, target, version):
    """Check the archive and put its contents in place of target."""
    digest = hashlib.sha256()
    with open(archive, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            digest.update(block)
    if digest.hexdigest() != sha256.lower():
        raise ValueError('The download is damaged.')

    # Next to the old one, so that swapping them is only renaming.
    work = tempfile.mkdtemp(prefix='.openroast-update-',
                            dir=os.path.dirname(target))
    try:
        if archive.endswith('.zip'):
            # keeps links and permissions, which zipfile does not
            subprocess.run(['/usr/bin/ditto', '-x', '-k', archive, work],
                           check=True, capture_output=True)
        else:
            shutil.unpack_archive(archive, work, filter='tar')
        found = [n for n in os.listdir(work) if not n.startswith(('.', '__'))]
        if len(found) != 1:
            raise ValueError('The package is not as expected.')
        new = os.path.join(work, found[0])
        check = subprocess.run([program(new), '--self-test'], timeout=180,
                               capture_output=True, text=True,
                               env=environment())
        if check.returncode or version not in check.stdout.split():
            logging.error('self-test: %s %s', check.stdout, check.stderr)
            raise ValueError('The new version does not work on this computer.')

        shutil.rmtree(target + OLD, ignore_errors=True)
        os.rename(target, target + OLD)
        try:
            os.rename(new, target)
        except OSError:
            os.rename(target + OLD, target)
            raise
    finally:
        shutil.rmtree(work, ignore_errors=True)


def remove_old():
    """The new version has started, so the previous one can go."""
    target = installed_at()
    if target and os.path.isdir(target + OLD):
        threading.Thread(target=shutil.rmtree, args=(target + OLD, True),
                         daemon=True).start()


def automatic():
    return roasters._settings().value('look_for_updates') not in (False, 'false')


def set_automatic(on):
    settings = roasters._settings()
    settings.setValue('look_for_updates', bool(on))
    settings.sync()


class Updater(QtCore.QObject):
    """Asks, downloads and installs. busy() tells if a roast is under way."""
    installed = QtCore.pyqtSignal(str) if hasattr(
        QtCore, 'pyqtSignal') else QtCore.Signal(str)

    def __init__(self, window, busy):
        super(Updater, self).__init__(window)
        self.window, self.busy = window, busy
        self.network = QtNetwork.QNetworkAccessManager(self)
        self.network.setTransferTimeout(30000)
        self.installed.connect(self._installed)
        self._working = False

    def _get(self, url, done):
        request = QtNetwork.QNetworkRequest(QtCore.QUrl(url))
        request.setHeader(
            QtNetwork.QNetworkRequest.KnownHeaders.UserAgentHeader, 'openroast')
        reply = self.network.get(request)
        reply.finished.connect(lambda: done(reply))
        return reply

    def _tell(self, text):
        QtWidgets.QMessageBox.information(self.window, 'Update', text)

    def look(self, quiet=True):
        """quiet: say something only if there is an update."""
        if not self._working:
            self._working = True
            self._get(RELEASES, lambda reply: self._answer(reply, quiet))

    def _answer(self, reply, quiet):
        self._working = False
        reply.deleteLater()
        try:
            if reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError:
                raise ValueError(reply.errorString())
            update = find_update(json.loads(bytes(reply.readAll())))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            logging.error('no answer about updates: %s', error)
            if not quiet:
                self._tell('Could not look for updates.\n\n%s' % error)
            return
        if self.busy():
            return              # ask at the next start
        if update is None:
            if not quiet:
                self._tell('You have the latest version, %s.' % __version__)
            return
        self._offer(update)

    def _offer(self, update):
        target = installed_at()
        reason = ('This copy was not installed as a package.'
                  if target is None else why_not(target))
        box = QtWidgets.QMessageBox(self.window)
        box.setWindowTitle('Update')
        box.setText('Openroast %s is available. You have %s.' % (
            update['version'], __version__))
        box.setInformativeText(
            reason or 'Openroast restarts when it is installed.')
        box.setDetailedText(update['notes'])
        yes = box.addButton('OPEN PAGE' if reason else 'INSTALL',
                            QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        box.addButton('LATER', QtWidgets.QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not yes:
            return
        if reason:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(PAGE))
        else:
            self._download(update, target)

    def _download(self, update, target):
        self._working = True
        self._folder = tempfile.TemporaryDirectory()
        path = os.path.join(self._folder.name, asset_name())
        out = open(path, 'wb')
        self.progress = QtWidgets.QProgressDialog(
            'Downloading Openroast %s' % update['version'], 'CANCEL', 0,
            max(1, update['size'] // 1024), self.window)
        self.progress.setWindowTitle('Update')
        self.progress.setMinimumDuration(0)
        self.progress.setAutoClose(False)
        self.progress.setAutoReset(False)

        def received():
            out.write(bytes(reply.readAll()))
            self.progress.setValue(out.tell() // 1024)
            if out.tell() > MAX_SIZE:
                reply.abort()

        def done(reply):
            reply.deleteLater()
            failed = reply.error() != QtNetwork.QNetworkReply.NetworkError.NoError
            if not failed:
                out.write(bytes(reply.readAll()))
            out.close()
            if failed:
                self._installed('' if self.progress.wasCanceled()
                                else reply.errorString())
                return
            self.progress.setCancelButton(None)
            self.progress.setLabelText('Checking the new version')
            self.progress.setRange(0, 0)
            threading.Thread(target=work, daemon=True).start()

        def work():
            try:
                install(path, update['sha256'], target, update['version'])
                self.installed.emit('ok')
            except Exception as error:
                logging.exception('the update failed')
                self.installed.emit(str(error) or type(error).__name__)

        reply = self._get(update['url'], done)
        reply.readyRead.connect(received)
        self.progress.canceled.connect(reply.abort)

    def _installed(self, result):
        """result: 'ok', an error, or nothing if it was canceled."""
        self._working = False
        self.progress.close()
        self._folder.cleanup()
        if result == 'ok':
            if self.busy():
                self._tell('The update is installed. It is used from the next '
                           'start on.')
            else:
                self.restart()
        elif result:
            self._tell('The update was not installed, you still have %s.\n\n%s'
                       % (__version__, result))

    def restart(self):
        target = installed_at()
        self.window.close()         # ends the connection to the roaster
        if target.endswith('.app'):
            command = ['/usr/bin/open', '-n', target]
        else:
            command = [program(target)]
        subprocess.Popen(command, env=environment(), start_new_session=True)
        QtWidgets.QApplication.quit()
