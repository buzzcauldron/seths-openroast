# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import logging
import os
import json
import shutil
import openroast

from openroast.qt import QtGui
from openroast.qt import QtCore
from openroast.qt import QtWidgets
from openroast.qt import QAction

from openroast import artisan
from openroast import phone
from openroast import roasters
from openroast import thermometer
from openroast import driver
from openroast import updater

from openroast.views import roastdialogs
from openroast.views import roasttab
from openroast.views import recipestab
from openroast.views import aboutwindow
from openroast.version import __version__

class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, recipes, roaster):
        super(MainWindow, self).__init__()

        # Define main window for the application.
        self.setWindowTitle("Seth's Openroast v%s" % __version__)
        self.setMinimumSize(800, 600)
        self.setContextMenuPolicy(QtCore.Qt.NoContextMenu)

        # keep a copy of roaster & recipes, needed here
        self.roaster = roaster
        self.recipes = recipes

        # Create toolbar.
        self.create_toolbar()

        # Create tabs.
        self.create_tabs(self.roaster, recipes)

        # Create menu.
        self.create_actions()
        self.create_menus()
        self.start_thermometer()
        self.phone = self.roast.phone = phone.Phone(self)
        self.phone.coolPressed.connect(self.roast.cool_from_phone)
        if roasters.phone_settings()[0]:
            try:
                self.phone.start(roasters.phone_settings()[1] or
                                 phone.new_secret())
            except OSError:
                logging.exception('no phone view')
        graph = self.roast.graphWidget
        if roasters.graph_view() in graph.VIEWS:
            graph.show_view(roasters.graph_view())
        graph.viewChanged = roasters.save_graph_view
        self.updater = updater.Updater(self, self.roast.check_roaster_status)
        self.driver = driver.Helper(self, lambda: self.roast.roaster.connected)


    def create_actions(self):
        # File menu actions.
        self.clearRoastAct = QAction(
            "&Clear",
            self,
            shortcut=QtGui.QKeySequence("Ctrl+Shift+C"),
            statusTip="Clear the roast window",
            triggered=self.roast.clear_roast)

        self.newRoastAct = QAction("&Roast Again", self,
            shortcut=QtGui.QKeySequence("Ctrl+R"),
            statusTip="Roast recipe again",
            triggered=self.roast.reset_current_roast)

        self.importRecipeAct = QAction("&Import Recipe", self,
            shortcut=QtGui.QKeySequence("Ctrl+I"),
            statusTip="Import a recipe file",
            triggered=self.import_recipe_file)

        self.exportRecipeAct = QAction("&Export Recipe", self,
            shortcut=QtGui.QKeySequence("Ctrl+E"),
            statusTip="Export a recipe file",
            triggered=self.export_recipe_file)

        self.saveRoastGraphAct = QAction("&Save Roast Graph", self,
            shortcut=QtGui.QKeySequence("Ctrl+K"),
            statusTip="Save an image of the roast graph",
            triggered=self.roast.save_roast_graph)

        self.saveRoastGraphCSVAct = QAction("&Save Roast Graph CSV", self,
            statusTip="Save the roast graph as a csv",
            triggered=self.roast.save_roast_graph_csv)

        self.artisanAct = QAction("Save All Roasts for &Artisan", self,
            statusTip="In Artisan: File > Import > Artisan CSV",
            triggered=self.save_for_artisan)

        self.openReferenceAct = QAction("&Open Reference Roast", self,
            shortcut=QtGui.QKeySequence("Ctrl+O"),
            statusTip="Show an earlier roast behind this one",
            triggered=self.roast.graphWidget.open_reference)

        self.clearReferenceAct = QAction("Remove Reference Roast", self,
            triggered=self.roast.graphWidget.clear_reference)

        self.notesAct = QAction("&Notes for This Roast", self,
            shortcut=QtGui.QKeySequence("Ctrl+N"),
            triggered=lambda: self.open_notes())
        self.logAct = QAction("Roast &Log", self,
            shortcut=QtGui.QKeySequence("Ctrl+L"),
            triggered=lambda: roastdialogs.RoastLogDialog(
                self, self.roast.graphWidget).exec())
        self.beansAct = QAction("&Beans", self,
            shortcut=QtGui.QKeySequence("Ctrl+B"),
            triggered=lambda: roastdialogs.BeansDialog(self).exec())
        self.suggestAct = QAction("&Suggest a Roast", self,
            statusTip="A recipe to begin with, for a bean and a degree of roast",
            triggered=self.suggest)
        self.phoneAct = QAction("&Phone View", self,
            statusTip="The roast on your iPhone or Android phone",
            triggered=lambda: roastdialogs.PhoneDialog(
                self, self.phone).exec())
        self.learnAct = QAction("&Learn From Earlier Roasts", self,
            statusTip="Off: the projection only uses the present roast")
        self.learnAct.setCheckable(True)
        self.learnAct.setChecked(roasters.learning())
        self.learnAct.toggled.connect(self.set_learning)
        self.tuneAct = QAction("&Improve Projection", self,
            statusTip="Let the projection learn from your saved roasts",
            triggered=lambda: roastdialogs.TuneDialog(self, self.roast).exec())

        self.alarmsAct = QAction("&Alarms", self,
            shortcut=QtGui.QKeySequence("Ctrl+T"),
            triggered=lambda: roastdialogs.AlarmsDialog(
                self, self.roast.alarms).exec())

        self.openAboutWindow = QAction("&About", self,
            statusTip="About openroast",
            triggered=self.open_about_window)

    def create_menus(self):
        menubar = self.menuBar()

        # Create file menu.
        self.fileMenu = menubar.addMenu("&File")
        self.fileMenu.addAction(self.clearRoastAct)
        self.fileMenu.addAction(self.newRoastAct)
        self.fileMenu.addSeparator()
        self.fileMenu.addAction(self.importRecipeAct)
        self.fileMenu.addAction(self.exportRecipeAct)
        self.fileMenu.addSeparator()
        self.fileMenu.addAction(self.openReferenceAct)
        self.fileMenu.addAction(self.clearReferenceAct)
        self.fileMenu.addSeparator()
        self.fileMenu.addAction(self.saveRoastGraphAct)
        self.fileMenu.addAction(self.saveRoastGraphCSVAct)
        self.fileMenu.addAction(self.artisanAct)
        self.fileMenu.addSeparator()

        # Create roast menu.
        self.roastMenu = menubar.addMenu("R&oast")
        for action in (self.suggestAct, self.notesAct, self.logAct, self.beansAct,
                       self.alarmsAct):
            self.roastMenu.addAction(action)
        self.roastMenu.addSeparator()
        for action in (self.phoneAct, self.learnAct, self.tuneAct):
            self.roastMenu.addAction(action)

        self.tuneAct.setEnabled(roasters.learning())

        # Create roaster menu.
        self.roasterMenu = menubar.addMenu("&Roaster")
        self.roasterGroup = QtGui.QActionGroup(self)
        current = roasters.selected_model()
        for model, label in roasters.MODELS:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(model == current)
            action.setData(model)
            self.roasterGroup.addAction(action)
            self.roasterMenu.addAction(action)
        self.roasterGroup.triggered.connect(self.select_roaster)
        if os.environ.get('OPENROAST_ROASTER'):
            # The environment decides, so a choice here would do nothing.
            self.roasterGroup.setEnabled(False)

        self.roasterMenu.addSeparator()
        self.coolPulsesAct = QAction("SR700: cool between heat pulses", self)
        self.coolPulsesAct.setCheckable(True)
        self.coolPulsesAct.setChecked(roasters.sr700_cool_pulses())
        self.coolPulsesAct.setStatusTip(
            "For SR700s that keep heating when the heat is off")
        self.coolPulsesAct.setEnabled(hasattr(self.roaster, 'cool_pulses'))
        self.coolPulsesAct.toggled.connect(self.set_cool_pulses)
        self.roasterMenu.addAction(self.coolPulsesAct)

        self.heatAct = QAction("SR700: heat control", self,
            triggered=lambda: roastdialogs.HeatDialog(
                self, self.roaster).exec())
        self.heatAct.setEnabled(hasattr(type(self.roaster), 'gains'))
        self.roasterMenu.addAction(self.heatAct)

        self.roasterMenu.addSeparator()
        self.tubeAct = QAction("Extension Tube on the SR700", self)
        self.tubeAct.setCheckable(True)
        self.tubeAct.setChecked(roasters.extension_tube())
        self.tubeAct.setToolTip('For larger batches. It is written in the '
                                'notes of each roast.')
        self.tubeAct.toggled.connect(self.set_extension_tube)
        self.roasterMenu.addAction(self.tubeAct)
        self.thermometerMenu = self.roasterMenu.addMenu("Second Thermometer")
        # The ports are looked up each time.
        self.thermometerMenu.aboutToShow.connect(self.fill_thermometer_menu)

        # Create help menu.
        self.helpMenu = menubar.addMenu("&Help")
        self.helpMenu.addAction(self.openAboutWindow)
        self.helpMenu.addSeparator()
        self.updateAct = QAction("Look for &Updates", self,
            triggered=lambda: self.look_for_updates())
        self.helpMenu.addAction(self.updateAct)
        self.autoUpdateAct = QAction("Look for Updates at Start", self)
        self.autoUpdateAct.setCheckable(True)
        self.autoUpdateAct.setChecked(updater.automatic())
        self.autoUpdateAct.toggled.connect(updater.set_automatic)
        self.helpMenu.addAction(self.autoUpdateAct)

    def create_toolbar(self):
        # Create toolbar.
        self.mainToolBar = self.addToolBar('mainToolBar')
        self.mainToolBar.setMovable(False)
        self.mainToolBar.setFloatable(False)

        # Add logo.
        self.logo = QtWidgets.QLabel("Seth's Openroast")
        self.logo.setObjectName("logo")
        self.mainToolBar.addWidget(self.logo)

        # Add roasting tab button.
        self.roastTabButton = QtWidgets.QPushButton("ROAST", self)
        self.roastTabButton.setObjectName("toolbar")
        self.roastTabButton.clicked.connect(self.select_roast_tab)
        self.mainToolBar.addWidget(self.roastTabButton)

        # Add recipes tab button.
        self.recipesTabButton = QtWidgets.QPushButton("RECIPES", self)
        self.recipesTabButton.setObjectName("toolbar")
        self.recipesTabButton.clicked.connect(self.select_recipes_tab)
        self.mainToolBar.addWidget(self.recipesTabButton)

        # Add spacer to set login button on the right.
        self.spacer = QtWidgets.QWidget()
        self.spacer.setSizePolicy(
            QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        self.mainToolBar.addWidget(self.spacer)

        # Add buttons to array to be disabled on selection.
        self.tabButtons = [self.roastTabButton,
                           self.recipesTabButton]

    def create_tabs(self, roaster, recipes):
        self.tabs = QtWidgets.QStackedWidget()

        # Create widgets to add to tabs.
        self.roast = roasttab.RoastTab(
            roaster, recipes)
        self.recipes = recipestab.RecipesTab(
            roastTabObject=self.roast,
            MainWindowObject=self,
            recipes_object=self.recipes)

        # Add widgets to tabs.
        self.tabs.insertWidget(0, self.roast)
        self.tabs.insertWidget(1, self.recipes)

        # Set the tabs as the central widget.
        self.setCentralWidget(self.tabs)

        # Set the roast button disabled.
        self.roastTabButton.setEnabled(False)

    def select_roast_tab(self):
        self.tabs.setCurrentIndex(0)
        self.change_blocked_button(0)

    def select_recipes_tab(self):
        self.tabs.setCurrentIndex(1)
        self.change_blocked_button(1)

    def change_blocked_button(self, index):
        # Set all buttons enabled.
        for button in self.tabButtons:
            button.setEnabled(True)

        # Set selected button disabled.
        self.tabButtons[index].setEnabled(False)

    def import_recipe_file(self):
        try:
            recipeFile = QtWidgets.QFileDialog.getOpenFileName(self, 'Select Recipe',
                os.path.expanduser('~/'), 'Recipes (*.json);;All Files (*)')
            shutil.copy2(recipeFile[0],
                os.path.expanduser('~/Documents/Openroast/Recipes/My Recipes/'))
        except FileNotFoundError:
            # Occurs if file browser is canceled
            pass
        else:
            pass

    def export_recipe_file(self):
        try:
            recipeFile = QtWidgets.QFileDialog.getSaveFileName(self, 'Export Recipe',
                os.path.expanduser('~/'), 'Recipes (*.json);;All Files (*)')
            jsonObject = json.dumps(
                self.recipes.currentlySelectedRecipe, indent=4)

            file = open(recipeFile[0], 'w')
            file.write(jsonObject)
            file.close()
        except FileNotFoundError:
            # Occurs if file browser is canceled
            pass
        else:
            pass

    def select_roaster(self, action):
        if action.data() == roasters.selected_model():
            return
        roasters.save_model(action.data())
        QtWidgets.QMessageBox.information(self, "Roaster changed",
            "Restart Openroast to use the " + action.text() + ".")

    def save_for_artisan(self):
        try:
            count = artisan.write_all()
        except OSError as error:
            QtWidgets.QMessageBox.warning(self, 'Not saved', str(error))
            return
        QtWidgets.QMessageBox.information(
            self, 'Roasts for Artisan', '%d roasts are in\n%s\n\nIn Artisan: '
            'File > Import > Artisan CSV' % (count, artisan.folder()))

    def suggest(self):
        if self.roast.check_roaster_status():
            QtWidgets.QMessageBox.warning(
                self, 'Suggest a Roast', 'Not during a roast.')
            return
        dialog = roastdialogs.SuggestDialog(self, self.roast.graphWidget.roaster)
        if not dialog.exec() or self.roast.check_roaster_status():
            return
        self.roast.clear_roast()
        self.recipes.recipes_obj.load_recipe_json(dialog.recipe)
        if dialog.name():
            self.roast.graphWidget.notes['bean'] = dialog.name()
        self.roast.load_recipe_into_roast_tab()
        self.select_roast_tab()

    def set_extension_tube(self, on):
        roasters.save_extension_tube(on)

    def set_learning(self, on):
        roasters.save_learning(on)
        self.tuneAct.setEnabled(on)
        self.roast.graphWidget.forget_model()

    def set_cool_pulses(self, on):
        """Takes effect at once, also during a roast."""
        self.roaster.cool_pulses = on
        roasters.save_sr700_cool_pulses(on)

    def open_notes(self):
        graph = self.roast.graphWidget
        dialog = roastdialogs.NotesDialog(self, graph.notes)
        if dialog.exec():
            graph.notes = dialog.notes
            if graph.autosavePath:
                graph.autosave()

    def fill_thermometer_menu(self):
        port, unit, place = roasters.thermometer_settings()
        menu = self.thermometerMenu
        menu.clear()
        ports = thermometer.ports()
        if os.environ.get('OPENROAST_MOCK', '0') == '1':
            ports.append((thermometer.SIMULATED, 'Simulated'))
        if port and port not in dict(ports):
            ports.append((port, '%s (not connected)' % port))
        for choices, current, key in (
                ([(None, 'Off')] + ports, port, 'port'),
                ((('C', 'It sends Celsius'), ('F', 'It sends Fahrenheit')),
                 unit, 'unit'),
                ((('beans', 'It is in the beans'), ('air', 'It is in the air')),
                 place, 'place')):
            group = QtGui.QActionGroup(menu)
            for value, label in choices:
                action = QAction(label, menu)
                action.setCheckable(True)
                action.setChecked(value == current)
                action.triggered.connect(
                    lambda _checked=False, key=key, value=value:
                    self.set_thermometer(**{key: value}))
                group.addAction(action)
                menu.addAction(action)
            menu.addSeparator()

    def set_thermometer(self, **changes):
        port, unit, place = roasters.thermometer_settings()
        new = dict(dict(port=port, unit=unit, place=place), **changes)
        roasters.save_thermometer_settings(**new)
        self.start_thermometer()

    def start_thermometer(self):
        port, unit, place = roasters.thermometer_settings()
        if self.roast.thermometer is None:
            self.roast.thermometer = thermometer.Thermometer()
        self.roast.thermometer.stop()
        self.roast.thermometer_place = place
        simulated = os.environ.get('OPENROAST_MOCK', '0') == '1'
        if port == thermometer.SIMULATED and not simulated:
            return
        if port:
            self.roast.thermometer.start(
                port, unit == 'C', lambda: self.roaster.current_temp)

    def look_for_updates(self):
        if self.roast.check_roaster_status():
            QtWidgets.QMessageBox.information(self, 'Update',
                'Not during a roast. Try again when it is over.')
        else:
            self.updater.look(quiet=False)

    def open_about_window(self):
        self.aboutWindow = aboutwindow.About()
        self.aboutWindow.exec()

    def closeEvent(self, event):
        self.phone.stop()
        self.roast.graphWidget.autosave()
        self.roast.keep_session()
        self.roaster.disconnect()
        self.roast.thermometer.stop()
