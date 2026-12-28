# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import os
import time
import datetime
from contextlib import contextmanager
from multiprocessing import sharedctypes

from openroast.qt import QtCore
from openroast.qt import QtWidgets

from openroast import analysis
from openroast.views import customqtwidgets


@contextmanager
def signals_blocked(*widgets):
    """Show values without the widgets reporting them as user input."""
    previous = [w.blockSignals(True) for w in widgets]
    try:
        yield
    finally:
        for widget, state in zip(widgets, previous):
            widget.blockSignals(state)


class RoastTab(QtWidgets.QWidget):
    def __init__(self, roaster, recipes):
        super(RoastTab, self).__init__()

        # Class variables.
        self.sectTimeSliderPressed = False
        self.tempSliderPressed = False

        # Use a blinker for connect_state == CS_CONNECTING...
        self._connecting_blinker = True
        self._shown_fault = None
        self._last_state = None
        self.CONNECT_TXT_PLEASE_CONNECT = "Please connect your roaster."
        self.CONNECT_TXT_CONNECTING = "Found roaster, connecting. This could take >20 seconds "

        # process-safe flag to schedule controller vars update from recipe obj
        self._flag_update_controllers = sharedctypes.Value('i', 0)

        # store roaster object
        self.roaster = roaster
        # store recipes object
        self.recipes = recipes

        # Create the tab ui.
        self.create_ui()

        # Update initial GUI information
        self.update_section_time()
        self.update_total_time()

        # Create timer to update gui data.
        self.timer = QtCore.QTimer()
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.update_data)
        self.timer.start()

        # Set the roast tab diabled when starting.
        self.setEnabled(False)

    def create_ui(self):
        # Create the main layout for the roast tab.
        self.layout = QtWidgets.QGridLayout()

        # Create graph widget.
        self.graphWidget = customqtwidgets.RoastGraphWidget(
            animated = True,
            updateMethod = self.graph_get_data,
            animatingMethod = self.check_roaster_status)
        self.layout.addWidget(self.graphWidget.widget, 0, 0)
        self.layout.setColumnStretch(0, 1)

        # Create right pane.
        self.rightPane = self.create_right_pane()
        self.layout.addLayout(self.rightPane, 0, 1)

        # Create progress bar.
        self.progressBar = self.create_progress_bar()
        self.layout.addLayout(self.progressBar, 1, 0, 1, 2, QtCore.Qt.AlignCenter)

        # Create not connected label.
        self.connectionStatusLabel = QtWidgets.QLabel(self.CONNECT_TXT_PLEASE_CONNECT)
        self.connectionStatusLabel.setObjectName("connectionStatus")
        self.connectionStatusLabel.setAlignment(QtCore.Qt.AlignCenter)
        self.layout.addWidget(self.connectionStatusLabel, 0, 0)

        # Set main layout for widget.
        self.setLayout(self.layout)

    def check_roaster_status(self):
        if (self.roaster.get_roaster_state() == 'roasting' or
                self.roaster.get_roaster_state() == 'cooling'):
            return True
        else:
            return False

    def graph_get_data(self):
        # The target means nothing while cooling.
        roasting = self.roaster.get_roaster_state() == 'roasting'
        self.graphWidget.append_x(
            self.roaster.current_temp,
            self.roaster.target_temp if roasting else float('nan'))

    def follow_roast_state(self):
        """Mark the end of the heat, and save the roast when it is over."""
        state, before = self.roaster.get_roaster_state(), self._last_state
        self._last_state = state
        if state == before:
            return
        events = self.graphWidget.events
        if before == 'roasting' and 'DROP' not in events:
            self.graphWidget.mark('DROP')
        elif state == 'roasting' and 'DROP' in events:
            self.graphWidget.mark('DROP')       # it went on after all
        if state not in ('roasting', 'cooling'):
            self.graphWidget.autosave()

    def mark_event(self, name):
        self.eventButtons[name].setChecked(self.graphWidget.mark(name))

    def save_roast_graph(self):
        self.graphWidget.save_roast_graph()

    def save_roast_graph_csv(self):
        self.graphWidget.save_roast_graph_csv()

    def update_data(self):
        self.follow_roast_state()

        # Update temperature widgets.
        self.currentTempLabel.setText(str(self.roaster.current_temp))

        # Update timers.
        self.update_section_time()
        self.update_total_time()

        # Update current section progress bar.
        if(self.recipes.check_recipe_loaded()):
            section_time = self.recipes.get_current_section_time()
            # A step may last 0 seconds, and the time left can be changed to
            # more than the step has.
            value = 100
            if section_time > 0:
                value = round(100 * (section_time -
                                     self.roaster.time_remaining) / section_time)
                value = min(100, max(0, value))

            self.sectionBars[self.recipes.get_current_step_number()].setValue(value)

        # Check connection status of the openroast.roaster.
        if self.roaster.connected:
            self.connectionStatusLabel.setHidden(True)
            self.setEnabled(True)
        else:
            if (self.roaster.connect_state == self.roaster.CS_CONNECTING and
                    not hasattr(self.roaster, 'connect_message')):
                # this means that the roaster has just been plugged in
                # sometimes, it takes a while to complete the connection...
                connecting_str = self.CONNECT_TXT_CONNECTING
                if self._connecting_blinker:
                    connecting_str += "  ...   "
                else:
                    connecting_str += "     ..."
                self._connecting_blinker = not self._connecting_blinker
                self.connectionStatusLabel.setText(connecting_str)
            else:
                self.connectionStatusLabel.setText(getattr(
                    self.roaster, 'connect_message',
                    self.CONNECT_TXT_PLEASE_CONNECT))
            self.connectionStatusLabel.setHidden(False)
            self.setEnabled(False)

        # Tell the user why the roaster driver ended a roast.
        fault = getattr(self.roaster, 'fault', None)
        if fault != self._shown_fault:
            self._shown_fault = fault
            if fault:
                self.faultBox = QtWidgets.QMessageBox(
                    QtWidgets.QMessageBox.Icon.Critical, 'Roast stopped',
                    fault, parent=self)
                self.faultBox.open()    # does not block the timers

        # if openroast.roaster has moved the recipe to the next section,
        # update the controller-related info onscreen.
        # print("roasttab.update_data: f_u_c = %s" %  self._flag_update_controllers.value)
        if self._flag_update_controllers.value:
            self._flag_update_controllers.value = 0
            self.update_controllers()

    def create_right_pane(self):
        rightPane = QtWidgets.QVBoxLayout()

        # Create guage window.
        guageWindow = self.create_gauge_window()
        rightPane.addLayout(guageWindow)

        # Create sliders.
        sliderPanel = self.create_slider_panel()
        rightPane.addLayout(sliderPanel)

        # Create button panel.
        buttonPanel = self.create_button_panel()
        rightPane.addLayout(buttonPanel)
        rightPane.addLayout(self.create_event_panel())

        # Add a bottom spacer to keep sizing.
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        rightPane.addWidget(spacer)

        return rightPane

    def create_progress_bar(self):
        progressBar = QtWidgets.QGridLayout()
        progressBar.setSpacing(0)

        # An array to hold all progress bars.
        self.sectionBars = []

        if(self.recipes.check_recipe_loaded()):
            counter = 0

            for i in range(0, self.recipes.get_num_recipe_sections()):
                # Calculate display time and generate label text.
                time = self.recipes.get_section_time(i)
                minutes, seconds = self.calc_display_time(time)
                labelText = (str(minutes) +  ":" + str(seconds) + "@" +
                    str(self.recipes.get_section_temp(i)))

               # Create label for section.
                label = QtWidgets.QLabel(labelText)
                label.setObjectName("progressLabel")
                label.setAlignment(QtCore.Qt.AlignCenter)
                progressBar.addWidget(label, 0, i)

               # Create progress bar for section.
                bar = QtWidgets.QProgressBar(self)
                bar.setTextVisible(False)

                # Add css styling based upon the order of the progress bars.
                if(i == 0):
                    bar.setObjectName("firstProgressBar")
                elif(i == self.recipes.get_num_recipe_sections() - 1):
                    bar.setObjectName("lastProgressBar")
                else:
                    bar.setObjectName("middleProgressBar")

                # Add progress bar to layout and array.
                self.sectionBars.append(bar)
                progressBar.addWidget(bar, 0, i)

                # Add stretch factor to column based upon minutes.
                progressBar.setColumnStretch(i, time)

                # Make the counter equal to i.
                counter = i

           # Create next button.
            nextButton = QtWidgets.QPushButton("NEXT")
            nextButton.setObjectName("nextButton")
            nextButton.clicked.connect(self.next_section)
            progressBar.addWidget(nextButton, 0, (counter + 1))

        return progressBar

    def recreate_progress_bar(self):
        # Remove all existing widgets from progressbar layout
        for i in reversed(range(self.progressBar.count())):
            self.progressBar.itemAt(i).widget().setParent(None)

        self.progressBar = self.create_progress_bar()
        self.layout.addLayout(self.progressBar, 1, 0, 1, 2, QtCore.Qt.AlignCenter)

    def calc_display_time(self, time):
        minutes, seconds = divmod(time, 60)
        return (minutes, '%02d' % seconds)

    def create_gauge_window(self):
        guageWindow = QtWidgets.QGridLayout()

        # Create current temp gauge.
        self.currentTempLabel = QtWidgets.QLabel("150")
        currentTemp = self.create_info_box("CURRENT TEMP", "tempGuage",
            self.currentTempLabel)
        guageWindow.addLayout(currentTemp, 0, 0)

        # Create target temp gauge.
        self.targetTempLabel = QtWidgets.QLabel()
        targetTemp = self.create_info_box("TARGET TEMP", "tempGuage", self.targetTempLabel)
        guageWindow.addLayout(targetTemp, 0, 1)

        # Create current time.
        self.sectionTimeLabel = QtWidgets.QLabel()
        currentTime = self.create_info_box("CURRENT SECTION TIME", "timeWindow", self.sectionTimeLabel)
        guageWindow.addLayout(currentTime, 1, 0)

        # Create totalTime.
        self.totalTimeLabel = QtWidgets.QLabel()
        totalTime = self.create_info_box("TOTAL TIME", "timeWindow", self.totalTimeLabel)
        guageWindow.addLayout(totalTime, 1, 1)

        return guageWindow

    def create_button_panel(self):
        buttonPanel = QtWidgets.QGridLayout()

        # Create start roast button.
        self.startButton = QtWidgets.QPushButton("ROAST")
        self.startButton.setObjectName("roastButton")
        self.startButton.clicked.connect(self.roaster.roast)
        buttonPanel.addWidget(self.startButton, 0, 0)

        # Create cool button.
        self.coolButton = QtWidgets.QPushButton("COOL")
        self.coolButton.clicked.connect(self.cool_beans)
        buttonPanel.addWidget(self.coolButton, 0, 1)

        # Create stop roast button.
        self.stopButton = QtWidgets.QPushButton("STOP")
        self.stopButton.setObjectName("stopButton")
        self.stopButton.clicked.connect(self.roaster.idle)
        buttonPanel.addWidget(self.stopButton, 0, 2)

        return buttonPanel

    def create_event_panel(self):
        """Buttons to mark what happens to the beans."""
        eventPanel = QtWidgets.QHBoxLayout()
        eventPanel.setSpacing(0)
        self.eventButtons = {}
        for name in analysis.EVENTS:
            if name == 'DROP':
                continue            # marked automatically
            button = QtWidgets.QPushButton(name)
            button.setObjectName("eventButton")
            button.setCheckable(True)
            button.setToolTip('Mark this moment on the graph. Press again to '
                              'remove the mark.')
            button.clicked.connect(
                lambda _checked, name=name: self.mark_event(name))
            self.eventButtons[name] = button
            eventPanel.addWidget(button)
        return eventPanel

    def create_slider_panel(self):
        sliderPanel = QtWidgets.QGridLayout()
        sliderPanel.setColumnStretch(0, 3)

        # Create temperature slider label.
        tempSliderLabel = QtWidgets.QLabel("TARGET TEMP")
        sliderPanel.addWidget(tempSliderLabel, 0, 0)

        # Create temperature slider.
        self.tempSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.tempSlider.setRange(150, 550)
        self.tempSlider.valueChanged.connect(self.update_target_temp_slider)
        sliderPanel.addWidget(self.tempSlider, 1, 0)

        # Create temperature spin box.
        self.tempSpinBox = QtWidgets.QSpinBox()
        self.tempSpinBox.setObjectName("miniSpinBox")
        self.tempSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)      # Remove arrows.
        self.tempSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.tempSpinBox.setRange(150, 550)
        self.tempSpinBox.valueChanged.connect(self.update_target_temp_spin_box)
        self.tempSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        sliderPanel.addWidget(self.tempSpinBox, 1, 1)

        # Update temperature data.
        self.update_target_temp()

        # Create timer slider label.
        timeSliderLabel = QtWidgets.QLabel("SECTION TIME")
        sliderPanel.addWidget(timeSliderLabel, 2, 0)

        # Create timer slider.
        self.sectTimeSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sectTimeSlider.setRange(0, 900)
        self.sectTimeSlider.valueChanged.connect(self.update_sect_time_slider)
        sliderPanel.addWidget(self.sectTimeSlider, 3, 0)

        # Create mini timer spin box.
        self.sectTimeSpinBox = customqtwidgets.TimeEditNoWheel()
        self.sectTimeSpinBox.setObjectName("miniSpinBox")
        self.sectTimeSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)      # Remove arrows.
        self.sectTimeSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.sectTimeSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        self.sectTimeSpinBox.setDisplayFormat("mm:ss")
        self.sectTimeSpinBox.timeChanged.connect(self.update_sect_time_spin_box)
        sliderPanel.addWidget(self.sectTimeSpinBox, 3, 1)

        # Create fan speed slider.
        fanSliderLabel = QtWidgets.QLabel("FAN SPEED")
        sliderPanel.addWidget(fanSliderLabel, 4, 0)

        # Create fan speed slider.
        self.fanSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.fanSlider.setRange(1, 9)
        self.fanSlider.valueChanged.connect(self.update_fan_speed_slider)
        sliderPanel.addWidget(self.fanSlider, 5, 0)

        # Create mini fan spin box
        self.fanSpeedSpinBox = QtWidgets.QSpinBox()
        self.fanSpeedSpinBox.setObjectName("miniSpinBox")
        self.fanSpeedSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)      # Remove arrows.
        self.fanSpeedSpinBox.setRange(1, 9)
        self.fanSpeedSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        self.fanSpeedSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.fanSpeedSpinBox.valueChanged.connect(self.update_fan_spin_box)
        sliderPanel.addWidget(self.fanSpeedSpinBox, 5, 1)

        return sliderPanel

    def create_info_box(self, labelText, objectName, valueLabel):
        # Create temp/time info boxes.
        infoBox = QtWidgets.QVBoxLayout()
        infoBox.setSpacing(0)
        label = QtWidgets.QLabel(labelText)
        label.setObjectName("label")
        valueLabel.setAlignment(QtCore.Qt.AlignCenter)
        valueLabel.setObjectName(objectName)
        infoBox.addWidget(label)
        infoBox.addWidget(valueLabel)
        return infoBox

    def update_target_temp(self):
        target_temp = self.roaster.target_temp
        self.targetTempLabel.setText(str(target_temp))
        with signals_blocked(self.tempSlider, self.tempSpinBox):
            self.tempSlider.setValue(target_temp)
            self.tempSpinBox.setValue(target_temp)

    def update_target_temp_spin_box(self):
        self.targetTempLabel.setText(str(self.tempSpinBox.value()))
        self.tempSlider.setValue(self.tempSpinBox.value())
        self.roaster.target_temp = self.tempSpinBox.value()

    def update_target_temp_slider(self):
        self.targetTempLabel.setText(str(self.tempSlider.value()))
        self.tempSpinBox.setValue(self.tempSlider.value())
        self.roaster.target_temp = self.tempSlider.value()

    def update_fan_info(self):
        fan_speed = self.roaster.fan_speed
        with signals_blocked(self.fanSlider, self.fanSpeedSpinBox):
            self.fanSlider.setValue(fan_speed)
            self.fanSpeedSpinBox.setValue(fan_speed)

    def update_fan_speed_slider(self):
        self.fanSpeedSpinBox.setValue(self.fanSlider.value())
        self.roaster.fan_speed = self.fanSlider.value()

    def update_fan_spin_box(self):
        self.fanSlider.setValue(self.fanSpeedSpinBox.value())
        self.roaster.fan_speed = self.fanSpeedSpinBox.value()

    def set_section_time(self):
        self.sectionTimeLabel.setText(time.strftime("%M:%S",
            time.gmtime(self.sectTimeSlider.value())))
        self.roaster.time_remaining = self.sectTimeSlider.value()

    def update_section_time(self):
        # Display only. Writing the time back would cut it to the range of the
        # slider, and could undo a step change made by the section timer.
        remaining = self.roaster.time_remaining
        with signals_blocked(self.sectTimeSlider, self.sectTimeSpinBox):
            self.sectTimeSlider.setValue(remaining)
            self.sectTimeSpinBox.setTime(
                QtCore.QTime(0, 0, 0).addSecs(remaining))

        self.sectionTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(remaining))))

    def update_sect_time_spin_box(self):
        self.sectionTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(QtCore.QTime(0, 0, 0).secsTo(self.sectTimeSpinBox.time())))))

        # The slider ends at 15 minutes, a longer time can only be typed.
        with signals_blocked(self.sectTimeSlider):
            self.sectTimeSlider.setValue(QtCore.QTime(0, 0, 0).secsTo(self.sectTimeSpinBox.time()))

        self.roaster.time_remaining = QtCore.QTime(0, 0, 0).secsTo(self.sectTimeSpinBox.time())

    def update_sect_time_slider(self):
        self.sectionTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(self.sectTimeSlider.value()))))

        self.sectTimeSpinBox.setTime(QtCore.QTime.fromString(str(time.strftime("%H:%M:%S",
            time.gmtime(self.sectTimeSlider.value())))))

        self.roaster.time_remaining = self.sectTimeSlider.value()

    def update_total_time(self):
        self.totalTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(self.roaster.total_time))))

    def clear_roast(self):
        """ This method will clear the openroast.roaster, recipe, and reset the gui back
        to their original state. """

        # Reset openroast.roaster.
        self.recipes.reset_roaster_settings()

        # Clear the recipe.
        self.recipes.clear_recipe()

        # Clear roast tab gui.
        self.clear_roast_tab_gui()

    def reset_current_roast(self):
        """ Used to reset the current loaded recipe """

        # Verify that the recipe is loaded and reset it.
        if(self.recipes.check_recipe_loaded()):
            self.recipes.restart_current_recipe()
            self.recreate_progress_bar()

        # Clear roast tab gui.
        self.clear_roast_tab_gui()

    def clear_roast_tab_gui(self):
        """ Clears all of the graphical elements on the roast tab """

        # Recreate the progress bar or remove it.
        self.recreate_progress_bar()

        # Clear sliders.
        self.update_section_time()
        self.update_fan_info()
        self.update_target_temp()

        # Set totalTime to zero.
        self.roaster.total_time = 0
        self.update_total_time()

        # Clear roast graph.
        self.graphWidget.clear_graph()
        for button in self.eventButtons.values():
            button.setChecked(False)

    def load_recipe_into_roast_tab(self):
        self.recipes.load_current_section()
        self.recreate_progress_bar()
        self.update_section_time()
        self.update_target_temp()
        self.update_fan_info()

    def cool_beans(self):
        self.recipes.cool_beans()
        self.update_controllers()

    def next_section(self):
        self.recipes.move_to_next_section()
        self.update_controllers()

    def update_controllers(self):
        self.update_section_time()
        self.update_target_temp()
        self.update_fan_info()

    def schedule_update_controllers(self):
        # print("roasttab.schedule_update_controllers called")
        self._flag_update_controllers.value = 1

    def get_recipe_object(self):
        return self.recipes
