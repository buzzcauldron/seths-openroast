# -*- coding: utf-8 -*-
# Roastero, released under GPLv3
import os
import sys
import inspect
import shutil
import logging
import pathlib
import signal
import multiprocessing
from openroast.qt import QtWidgets
from openroast.qt import QtGui
from openroast.qt import QtCore

# Set OPENROAST_MOCK=1 to run against a simulated roaster.
MOCK_HARDWARE = os.environ.get('OPENROAST_MOCK', '0') == '1'
from openroast.controllers import recipe
from openroast.views import mainwindow
from openroast import roasters
from openroast import station
from openroast import store
from openroast import updater
from openroast.version import __version__
from openroast import page3d
from openroast import phone
from openroast import utils as utils


class OpenroastApp(object):
    """Main application class."""
    def __init__(self):
        """Set up application, styles, fonts, and global object."""
        # app
        self.app = QtWidgets.QApplication(sys.argv)
        # fonts
        for name in utils.FONTS:
            QtGui.QFontDatabase.addApplicationFontFromData(
                QtCore.QByteArray(utils.get_resource_string(name)))
        # styles
        style = utils.get_resource_string(
            "static/mainStyle.css"
            ).decode("utf-8")
        style = style.replace(
            'static/images/downArrow.png',
            pathlib.Path(
                utils.get_resource_filename('static/images/downArrow.png')
                ).as_posix())
        style = style.replace(
            'static/images/upArrow.png',
            pathlib.Path(
                utils.get_resource_filename('static/images/upArrow.png')
                ).as_posix())
        QtWidgets.QApplication.setStyleSheet(self.app, style)

        # copy recipes to user folder, if it doesn't exist
        # (to prevent overwriting pre-existing user data!)
        self.check_user_folder()

        # initialize recipe amd roaster object
        self.roaster = roasters.create_roaster(
            roasters.selected_model(), mock=MOCK_HARDWARE)
        self.recipes = recipe.Recipe(self.roaster, self)
        if(not self.roaster.set_state_transition_func(
            self.recipes.move_to_next_section)):
            # signal an error somehow
            logging.error(
                "OpenroastApp.__init__ failed to set state transition "
                "callback.  This won't work."
                )

    def check_user_folder(self):
        """Checks copies user folder if no user folder exists."""
        user_folder = os.path.expanduser('~/Documents/Openroast/')

        # Check for Recipes itself: the parent may exist but be empty, e.g.
        # when it is a freshly mounted volume.
        if not os.path.isdir(os.path.join(user_folder, "Recipes")):
            # shutil.copytree("static/Recipes",
            #     os.path.join(user_folder, "Recipes"))
            shutil.copytree(
                utils.get_resource_filename("static/Recipes"),
                os.path.join(user_folder, "Recipes"))
        # New ones, for those who have the folder from an earlier version.
        new = os.path.join(user_folder, "Recipes", "Starting Points")
        if not os.path.isdir(new):
            shutil.copytree(utils.get_resource_filename(
                "static/Recipes/Starting Points"), new)

    def roasttab_flag_update_controllers(self):
        # print("app.roasttab_flag_update_controllers called")
        self.window.roast.schedule_update_controllers();

    def run_station(self):
        """Without a screen: a phone and a key instead. Does not return."""
        # Nobody sees the graph here, the phone draws its own.
        self.window.roast.graphWidget.graphCanvas.draw_idle = lambda: None
        self.station = station.Station(self.window.roast, self.window.phone)
        self.station.start()

        def end(*_):            # the computer shuts down: cool, save, end
            self.station.keys.stop()
            self.window.close()
            self.app.quit()
        for name in (signal.SIGTERM, signal.SIGINT):
            signal.signal(name, end)
        sys.exit(self.app.exec())

    def run(self):
        """Turn everything on."""
        # If a roast was under way when Openroast ended, go on cooling.
        session = store.read_session()
        if session and session['left'] and hasattr(
                self.roaster, 'resume_cooling'):
            self.roaster.resume_cooling(max(30, session['left']))
        self.roaster.auto_connect()
        self.window = mainwindow.MainWindow(
            self.recipes,
            self.roaster)
        if session:
            self.window.roast.restore(session)
        if station.wanted():
            self.run_station()
        self.window.show()
        updater.remove_old()
        if (self.window.roast.graphWidget.roaster == 'SR700' and
                not MOCK_HARDWARE):
            self.window.driver.start()
        if updater.automatic():
            QtCore.QTimer.singleShot(3000, self.window.updater.look)
        sys.exit(self.app.exec())


# def get_script_dir(follow_symlinks=True):
    # """Checks where the script is being executed from to verify the imports
    # will work properly."""
    # if getattr(sys, 'frozen', False):
        # path = os.path.abspath(sys.executable)
    # else:
        # path = inspect.getabsfile(get_script_dir)

    # if follow_symlinks:
        # path = os.path.realpath(path)

    # return os.path.dirname(path)


def log_exception(*exc_info):
    logging.error('Unexpected error', exc_info=exc_info)


def self_test():
    """Load everything a roast needs, without a roaster or a screen. A new
    version has to pass this before it replaces an old one."""
    import tempfile
    from importlib import import_module
    # The part of the Bluetooth library for this system is only loaded when it
    # is used, so a package may lack it.
    import_module('bleak.backends.%s.scanner' % (
        'corebluetooth' if sys.platform == 'darwin' else 'bluezdbus'))
    os.environ['OPENROAST_ROASTER'] = 'sr700'
    messages = []
    QtCore.qInstallMessageHandler(lambda *args: messages.append(args[-1]))
    with tempfile.TemporaryDirectory() as home:
        os.environ['HOME'] = os.environ['USERPROFILE'] = home
        app = OpenroastApp()
        app.window = mainwindow.MainWindow(app.recipes, app.roaster)
        app.window.grab()
        app.window.roast.graphWidget.graphCanvas.draw()
        app.window.close()
        # the simulated one has nothing to end
        getattr(app.roaster, 'terminate', lambda: None)()
    if '__DATA__' not in page3d.template():
        raise RuntimeError('the 3D page is missing')
    if any('stylesheet' in str(message) for message in messages):
        raise RuntimeError('the style sheet is not usable')
    print('Openroast %s works' % __version__)


def phone_address():
    """Print where the phone finds this roasting computer."""
    import socket
    import segno
    secret = roasters.phone_settings()[1]
    if not secret:
        sys.exit('Openroast has not run yet.')
    name = socket.gethostname().split('.')[0] + '.local'
    found = ['http://%s:%d/%s/' % (host, phone.PORT, secret)
             for host in (phone.address(), name) if host]
    print('\n'.join(found))
    # The number, if there is one: many Android phones do not find the name.
    segno.make(found[0]).terminal(compact=True)


def main():
    if '--version' in sys.argv:
        print(__version__)
        return
    if '--phone-address' in sys.argv:
        phone_address()
        return
    if '--self-test' in sys.argv:
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    # With its default hook PyQt ends the program on any error in a callback.
    # That must not happen during a roast: the roaster would be left alone.
    sys.excepthook = log_exception
    #os.chdir(get_script_dir())
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    if sys.platform != 'win32':
        # freshroastsr700 cannot be pickled, which the "spawn" (macOS) and
        # "forkserver" (Linux, Python 3.14+) default start methods require.
        multiprocessing.set_start_method('fork', force=True)
    multiprocessing.freeze_support()
    if '--self-test' in sys.argv:
        self_test()
        return
    app = OpenroastApp()
    app.run()


if __name__ == '__main__':
    main()
