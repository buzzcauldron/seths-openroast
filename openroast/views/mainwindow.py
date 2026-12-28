# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import os
import json
import shutil
import openroast

from openroast.qt import QtGui
from openroast.qt import QtCore
from openroast.qt import QtWidgets
from openroast.qt import QAction

from openroast import roasters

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

        self.openReferenceAct = QAction("&Open Reference Roast", self,
            shortcut=QtGui.QKeySequence("Ctrl+O"),
            statusTip="Show an earlier roast behind this one",
            triggered=self.roast.graphWidget.open_reference)

        self.clearReferenceAct = QAction("Remove Reference Roast", self,
            triggered=self.roast.graphWidget.clear_reference)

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
        self.fileMenu.addSeparator()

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

        # Create help menu.
        self.helpMenu = menubar.addMenu("&Help")
        self.helpMenu.addAction(self.openAboutWindow)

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

    def set_cool_pulses(self, on):
        """Takes effect at once, also during a roast."""
        self.roaster.cool_pulses = on
        roasters.save_sr700_cool_pulses(on)

    def open_about_window(self):
        self.aboutWindow = aboutwindow.About()
        self.aboutWindow.exec()

    def closeEvent(self, event):
        self.roast.graphWidget.autosave()
        self.roaster.disconnect()
