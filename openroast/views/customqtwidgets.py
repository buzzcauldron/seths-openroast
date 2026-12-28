# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import bisect
import csv
import json
import logging
import os
import time

from openroast.qt import QtCore
from openroast.qt import QtWidgets

import matplotlib
matplotlib.use('QtAgg')
# import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator, MultipleLocator
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

from openroast import analysis
from openroast import utils
from openroast.views.graph3d import Roast3D

for _name in utils.PIXEL_FONTS:
    font_manager.fontManager.addfont(utils.get_resource_filename(_name))


WHITE, LIGHT, GRAY, DIM = '#ffffff', '#b0b0b0', '#808080', '#333333'
NAN = float('nan')


def clock(seconds):
    return '%d:%02d' % divmod(int(max(seconds, 0)), 60)


class RoastGraphWidget():
    """Temperature and rate of rise over time, in two panels.

    The series differ in weight and dashes, not in color.
    """
    AUTOSAVE_SAMPLES = 60       # shorter roasts are not kept
    EARLIER_ROASTS = 9          # in the 3D view

    def __init__(self, animated=False, updateMethod=None, animatingMethod=None):
        self.updateMethod = updateMethod
        self.animated = animated
        # Check if graph should continue to graph.
        self.animatingMethod = animatingMethod
        self.smoother = analysis.LiveSmoother()
        self.rorTracker = analysis.RorTracker()
        self.reference = None           # (seconds, temperatures, events)
        self._hover = None              # seconds under the mouse
        self._marks = []                # artists that are redrawn every time
        self._reset()
        self.widget = self.create_graph()

    def _reset(self):
        self.counter = 0
        self.graphXValueList = []
        self.graphYValueList = []
        self.rawValueList = []          # unfiltered, for the CSV file
        self.rorValueList = []
        self.targetValueList = []
        self.events = {}
        self.autosavePath = None
        self.smoother.reset()
        self.rorTracker.reset()

    def create_graph(self):
        # Create the graph widget.
        graphWidget = QtWidgets.QWidget()
        graphWidget.setObjectName("graph")

        # VT323 lacks some characters, DejaVu Sans fills in.
        matplotlib.rcParams['font.family'] = ['VT323', 'DejaVu Sans']
        matplotlib.rcParams['font.size'] = 13.
        self.graphFigure = Figure(facecolor='black')
        self.graphCanvas = FigureCanvas(self.graphFigure)
        self.phaseLabel = QtWidgets.QLabel()
        self.phaseLabel.setObjectName("phases")
        self.readoutLabel = QtWidgets.QLabel()
        self._build_axes()

        # Add graph widgets to layout for graph.
        layout = QtWidgets.QVBoxLayout()
        layout.setSpacing(0)
        self.view3d = Roast3D()
        self._earlier = []
        self.button3d = QtWidgets.QPushButton('3D')
        self.button3d.setObjectName("eventButton")
        self.button3d.setCheckable(True)
        self.button3d.setToolTip('Show this roast in front of earlier ones')
        self.button3d.toggled.connect(self.show_3d)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.readoutLabel, 1)
        top.addWidget(self.button3d)
        self.views = QtWidgets.QStackedWidget()
        self.views.addWidget(self.graphCanvas)
        self.views.addWidget(self.view3d)
        layout.addLayout(top)
        layout.addWidget(self.views, 1)
        layout.addWidget(self.phaseLabel)
        graphWidget.setLayout(layout)
        # Long texts must not widen the window.
        for label in (self.phaseLabel, self.readoutLabel):
            label.setMinimumWidth(1)

        # Animate the the graph with new data
        if self.animated:
            self.graphTimer = QtCore.QTimer(graphWidget)
            self.graphTimer.timeout.connect(self.graph_tick)
            self.graphTimer.start(1000)
        self.graph_draw()
        self.graphCanvas.mpl_connect('resize_event', self._fit_margins)
        self.graphCanvas.mpl_connect('motion_notify_event', self._mouse_moved)
        self.graphCanvas.mpl_connect('figure_leave_event', self._mouse_moved)

        return graphWidget

    def _build_axes(self):
        """Create axes and lines once; later draws only update data."""
        ax, ror = self.graphAxes, self.rorAxes = self.graphFigure.subplots(
            2, 1, sharex=True, gridspec_kw=dict(height_ratios=(3, 1)))
        self.referenceLine, = ax.plot([], [], color=GRAY, linewidth=1.5)
        self.targetLine, = ax.plot([], [], color=LIGHT, linewidth=1,
            linestyle=(0, (4, 3)), drawstyle='steps-post')
        self.tempLine, = ax.plot([], [], color=WHITE, linewidth=2.5)
        self.rorLine, = ror.plot([], [], color=WHITE, linewidth=1.5)
        self.hoverLines = [a.axvline(0, color=LIGHT, linewidth=1, visible=False)
                           for a in (ax, ror)]

        for a, title in ((ax, 'TEMP \u00b0F'),
                         (ror, 'RATE OF RISE \u00b0F/MIN')):
            a.set_title(title, loc='left', color=LIGHT, fontsize=12, pad=4)
            a.set_facecolor('black')
            a.grid(True, color=DIM, linewidth=1)
            a.set_axisbelow(True)
            a.tick_params(colors=LIGHT, length=0)
            for name, spine in a.spines.items():
                spine.set_visible(name == 'bottom')
                spine.set_color(GRAY)
        ror.yaxis.set_major_locator(MaxNLocator(3))
        ror.xaxis.set_major_formatter(FuncFormatter(lambda s, _: clock(s)))
        self._fit_margins()

    def _legend(self):
        """Name the lines that are there."""
        entries = [(line, name) for line, name, there in (
            (self.tempLine, 'BEANS', True),
            (self.targetLine, 'TARGET', self.targetValueList),
            (self.referenceLine, 'REF', self.reference)) if there]
        old = self.graphAxes.get_legend()
        if old and len(old.get_texts()) == len(entries):
            return
        self.graphAxes.legend(*zip(*entries), loc='lower right',
            bbox_to_anchor=(1, 1), ncols=3, frameon=False, borderaxespad=0,
            borderpad=0.1, columnspacing=1, handlelength=1.6, handletextpad=0.4,
            fontsize=12, labelcolor=WHITE)

    def _fit_margins(self, event=None):
        """Reserve fixed pixel margins so labels fit at any panel size."""
        width, height = self.graphCanvas.get_width_height()
        self.graphFigure.subplots_adjust(
            left=min(36 / max(width, 1), 0.3),
            right=1 - min(18 / max(width, 1), 0.3),
            bottom=min(24 / max(height, 1), 0.3),
            top=1 - min(24 / max(height, 1), 0.2),
            # relative to the mean height of the two panels
            hspace=2 * 26 / max(height - 74, 26))
        self._set_time_ticks()

    def _set_time_ticks(self):
        """Time ticks on round values, as many as there is room for."""
        span = self.graphAxes.get_xlim()[1]
        room = (self.graphCanvas.get_width_height()[0] - 54) / 55
        ticks = min(8, max(1, room))
        step = next((s for s in (10, 15, 30, 60, 120, 180, 300)
                     if span / s <= ticks), 600)
        self.rorAxes.xaxis.set_major_locator(MultipleLocator(step))

    def graph_tick(self):
        # Only sample and redraw while a roast is running.
        if self.animatingMethod is not None and self.animatingMethod():
            self.updateMethod()
            self.graph_draw()

    # -- drawing --------------------------------------------------------------

    def _aligned_reference(self):
        """The reference, moved so that its beans go in when ours did."""
        seconds, temps, events = self.reference
        shift = 0
        if 'CHARGE' in events and 'CHARGE' in self.events:
            shift = self.events['CHARGE'] - events['CHARGE']
        return [s + shift for s in seconds], temps

    def graph_draw(self):
        x = self.graphXValueList
        self.tempLine.set_data(x, self.graphYValueList)
        self.targetLine.set_data(x, self.targetValueList)
        self.rorLine.set_data(x, self.rorValueList)
        ref_x, ref_y = self._aligned_reference() if self.reference else ([], [])
        self.referenceLine.set_data(ref_x, ref_y)

        # Sensible ranges while empty or nearly flat, growing with the data.
        temps = [t for t in self.graphYValueList + self.targetValueList + ref_y
                 if t == t] or [150, 450]
        self.graphAxes.set_xlim(0, max(x[-1:] + ref_x[-1:] + [60]))
        self.graphAxes.set_ylim(min(temps) - 10, max(temps) + 20)
        self.rorAxes.set_ylim(*self._ror_range())
        self._set_time_ticks()
        self._draw_events()
        self._legend()
        self._update_labels()
        self._update_3d()
        self.graphCanvas.draw_idle()

    def show_3d(self, on):
        if on:
            self._earlier = self._read_earlier()
        self.views.setCurrentIndex(1 if on else 0)
        self.graph_draw()

    def _read_earlier(self):
        """The latest saved roasts, without the current one."""
        folder, found = self.roasts_folder(), []
        try:
            names = sorted(os.listdir(folder), reverse=True)
        except OSError:
            return []
        for name in names:
            path = os.path.join(folder, name)
            if not name.endswith('.csv') or path == self.autosavePath:
                continue
            try:
                with open(path, encoding='utf-8') as lines:
                    seconds, temps, _ = analysis.read_log(lines)
            except (OSError, ValueError, KeyError, TypeError, csv.Error):
                continue
            # 2026-12-28_14-05-09.csv is shown as 12-28 14:05
            found.append((name[5:16].replace('_', ' ')[:8] + ':' + name[14:16],
                          seconds, temps))
            if len(found) == self.EARLIER_ROASTS:
                break
        return found

    def _update_3d(self):
        if self.button3d.isChecked():
            current = [('NOW', self.graphXValueList, self.graphYValueList)]
            self.view3d.set_roasts(current + self._earlier)

    def _ror_range(self):
        """Fit the part that matters: the first minute is steep and cooling
        falls fast, and both would flatten the rest."""
        drop = self.events.get('DROP', float('inf'))
        points = [(s, r) for s, r in zip(self.graphXValueList,
                                         self.rorValueList)
                  if r == r and s <= drop]
        rors = [r for s, r in points if s > 60] or [r for _, r in points]
        return min(rors + [0]) * 1.1 - 1, max(rors + [20]) * 1.1

    def _draw_events(self):
        for artist in self._marks:
            artist.remove()
        self._marks = []
        for name, at in self.events.items():
            for ax in (self.graphAxes, self.rorAxes):
                self._marks.append(ax.axvline(at, color=GRAY, linewidth=1,
                                              linestyle=':'))
            temp = self._value(self.graphYValueList, at)
            # On the left of its line, but the first ones have no room there.
            left = at > self.graphAxes.get_xlim()[1] * 0.06
            # Above or below the curve, where there is more room.
            low, high = self.graphAxes.get_ylim()
            above = temp < (low + high) / 2
            self._marks.append(self.graphAxes.annotate(
                '%s %s  %s\u00b0' % (name, clock(at),
                                    '--' if temp != temp else '%.0f' % temp),
                (at, 1 if above else 0), xycoords=('data', 'axes fraction'),
                xytext=(-2 if left else 2, -4 if above else 4),
                textcoords='offset points', rotation=90,
                ha='right' if left else 'left', va='top' if above else 'bottom',
                fontsize=12, color=WHITE, annotation_clip=True))
        crack = self.events.get('1C START')
        if crack is not None and self.graphXValueList:
            end = self.events.get('DROP', self.graphXValueList[-1])
            self._marks.append(self.graphAxes.axvspan(
                crack, end, color=WHITE, alpha=0.12, linewidth=0))

    def _value(self, values, seconds):
        """The value at a time; samples are one second apart, from 1."""
        if not values:
            return NAN
        return values[min(max(int(round(seconds)) - 1, 0), len(values) - 1)]

    def _mouse_moved(self, event):
        self._hover = event.xdata if getattr(event, 'inaxes', None) else None
        self._update_labels()
        self.graphCanvas.draw_idle()

    def _update_labels(self):
        """Numbers under the mouse, or the latest ones, and the phases."""
        x = self.graphXValueList
        at = x[-1] if x else None
        hovering = self._hover is not None and x
        if hovering:
            at = min(max(round(self._hover), 1), x[-1])
        for line in self.hoverLines:
            line.set_visible(bool(hovering))
            line.set_xdata([at or 0] * 2)
        text = ''
        if x:
            temp = self._value(self.graphYValueList, at)
            ror = self._value(self.rorValueList, at)
            text = '%s   %s\u00b0F   RoR %s' % (
                clock(at), '--' if temp != temp else '%.0f' % temp,
                '--' if ror != ror else '%+.0f' % ror)
            if self.reference and temp == temp:
                ref_x, ref_y = self._aligned_reference()
                if ref_x[0] <= at <= ref_x[-1]:
                    i = bisect.bisect_left(ref_x, at)
                    text += '   vs REF %+.0f\u00b0' % (temp - ref_y[i])
        self.readoutLabel.setText(text)
        self.phaseLabel.setText('  '.join(
            '%s --' % name if seconds is None else
            '%s %s %.0f%%' % (name, clock(seconds), percent)
            for name, seconds, percent in analysis.phases(
                self.events, x[-1] if x else 0)))

    # -- data -----------------------------------------------------------------

    def append_x(self, xCoord, target=NAN):
        self.counter += 1
        self.graphXValueList.append(self.counter)
        self.rawValueList.append(xCoord)
        self.targetValueList.append(target)
        # Spike-reject the reading, then derive the rate-of-rise curve.
        smoothed = self.smoother.process(xCoord)
        self.graphYValueList.append(smoothed)
        self.rorValueList.append(self.rorTracker.add(self.counter, smoothed))

    def mark(self, name):
        """Mark an event now, or remove its mark. Returns if it is marked."""
        if name in self.events:
            del self.events[name]
        elif self.graphXValueList:
            self.events[name] = self.graphXValueList[-1]
        if self.autosavePath:
            self.autosave()
        self.graph_draw()
        return name in self.events

    def clear_graph(self):
        self.autosave()
        self._reset()
        if self.button3d.isChecked():
            self._earlier = self._read_earlier()
        self.graph_draw()

    # -- files ----------------------------------------------------------------

    @staticmethod
    def roasts_folder():
        # Keep practice with the simulated roaster apart from real roasts.
        simulated = os.environ.get('OPENROAST_MOCK', '0') == '1'
        return os.path.expanduser('~/Documents/Openroast/' + (
            'Simulated Roasts' if simulated else 'Roasts'))

    def autosave(self):
        """Keep every roast. Never fails, it is called during a roast."""
        if len(self.graphXValueList) < self.AUTOSAVE_SAMPLES:
            return
        try:
            if self.autosavePath is None:
                os.makedirs(self.roasts_folder(), exist_ok=True)
                self.autosavePath = os.path.join(
                    self.roasts_folder(),
                    time.strftime('%Y-%m-%d_%H-%M-%S.csv'))
            with open(self.autosavePath, 'w', encoding='utf-8') as outfile:
                self.write_csv(outfile)
        except OSError:
            logging.exception('The roast could not be saved')

    def save_roast_graph(self):
        file_name = QtWidgets.QFileDialog.getSaveFileName(
            self.widget, 'Save Roast Graph', os.path.expanduser('~/'),
            'Graph (*.png);;All Files (*)')[0]
        if file_name:
            self.graphFigure.savefig(file_name, dpi=200)

    def write_csv(self, outfile):
        """Write raw readings plus the derived curves shown on the graph."""
        def number(value):
            return '' if value != value else '%.2f' % value

        names = {}
        for name, at in self.events.items():
            names.setdefault(at, []).append(name)
        outfile.write("Seconds,Temperature,Smoothed,RoR,Target,Event\n")
        for sec, raw, smooth, ror, target in zip(
                self.graphXValueList, self.rawValueList, self.graphYValueList,
                self.rorValueList, self.targetValueList):
            outfile.write("{0},{1},{2},{3},{4},{5}\n".format(
                sec - self.graphXValueList[0], raw, number(smooth), number(ror),
                '' if target != target else target,
                '+'.join(names.get(sec, []))))

    def save_roast_graph_csv(self):
        file_name = QtWidgets.QFileDialog.getSaveFileName(
            self.widget, 'Save Roast Graph CSV', os.path.expanduser('~/'),
            'CSV (*.csv);;All Files (*)')[0]
        if file_name:
            with open(file_name, 'w', encoding='utf-8') as outfile:
                self.write_csv(outfile)

    def load_reference(self, file_name):
        with open(file_name, encoding='utf-8') as lines:
            seconds, temps, events = analysis.read_log(lines)
        # Files count from 0, the graph from 1.
        self.reference = ([s + 1 for s in seconds], temps,
                          {name: s + 1 for name, s in events.items()})
        self.graph_draw()

    def open_reference(self):
        folder = self.roasts_folder()
        file_name = QtWidgets.QFileDialog.getOpenFileName(
            self.widget, 'Open Reference Roast',
            folder if os.path.isdir(folder) else os.path.expanduser('~/'),
            'CSV (*.csv);;All Files (*)')[0]
        if not file_name:
            return
        try:
            self.load_reference(file_name)
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            QtWidgets.QMessageBox.warning(self.widget, 'Roast not usable',
                '%s is not a roast saved by Openroast.' %
                os.path.basename(file_name))

    def clear_reference(self):
        self.reference = None
        self.graph_draw()


class ComboBoxNoWheel(QtWidgets.QComboBox):
    """A combobox with the wheel removed."""
    def __init__(self, *args, **kwargs):
        super(ComboBoxNoWheel, self).__init__()

    def wheelEvent(self, event):
        event.ignore()


class TimeEditNoWheel(QtWidgets.QTimeEdit):
    """A time edit combobox with the wheel removed."""
    def __init__(self, *args, **kwargs):
        super(TimeEditNoWheel, self).__init__()

    def wheelEvent(self, event):
        event.ignore()


class RecipeModel(QtWidgets.QFileSystemModel):
    """A Subclass of QFileSystemModel to add a column."""
    def __init__(self, *args, **kwargs):
        super(RecipeModel, self).__init__()

    def columnCount(self, parent = QtCore.QModelIndex()):
        return super(RecipeModel, self).columnCount()+1

    def data(self, index, role):
        if index.column() == self.columnCount() - 1:
            if role == QtCore.Qt.DisplayRole:
                filePath = self.filePath(index)
                if os.path.isfile(filePath):
                    with open(filePath) as json_data:
                        fileContents = json.load(json_data)
                    return fileContents["roastName"]
                else:
                    path = self.filePath(index)
                    position = path.rfind("/")
                    return path[position+1:]

        return super(RecipeModel, self).data(index, role)


class LogModel(QtWidgets.QFileSystemModel):
    """A Subclass of QFileSystemModel to add a column."""
    def __init__(self, *args, **kwargs):
        super(LogModel, self).__init__()

    def columnCount(self, parent = QtCore.QModelIndex()):
        return super(LogModel, self).columnCount()+1

    def data(self, index, role):
        if index.column() == self.columnCount() - 1:
            if role == Qt.DisplayRole:
                filePath = self.filePath(index)
                if os.path.isfile(filePath):
                    with open(filePath) as json_data:
                        fileContents = json.load(json_data)
                    return fileContents["recipeName"]
                else:
                    path = self.filePath(index)
                    position = path.rfind("/")
                    return path[position+1:]

        return super(LogModel, self).data(index, role)
