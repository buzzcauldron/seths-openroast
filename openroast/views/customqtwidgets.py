# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import os
import json

from openroast.qt import QtCore
from openroast.qt import QtWidgets

import matplotlib
matplotlib.use('QtAgg')
# import matplotlib.pyplot as plt
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MultipleLocator
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

from openroast import analysis


class RoastGraphWidget():
    def __init__(self, graphXValueList=None, graphYValueList=None,
            animated=False, updateMethod=None, animatingMethod=None):
        self.graphXValueList = graphXValueList or []
        self.graphYValueList = graphYValueList or []
        self.counter = 0
        self.smoother = analysis.LiveSmoother()
        # Unfiltered readings, kept for CSV export.
        self.rawValueList = list(self.graphYValueList)
        self.rorValueList = [float('nan')] * len(self.graphYValueList)
        self.rorTracker = analysis.RorTracker()
        self.updateMethod = updateMethod
        self.animated = animated
        # Check if graph should continue to graph.
        self.animatingMethod = animatingMethod

        self.widget = self.create_graph()

    def create_graph(self):
        # Create the graph widget.
        graphWidget = QtWidgets.QWidget()
        graphWidget.setObjectName("graph")

        # Style attributes of matplotlib.
        matplotlib.rcParams['lines.linewidth'] = 3
        matplotlib.rcParams['lines.color'] = '#2a2a2a'
        matplotlib.rcParams['font.size'] = 10.
        self.graphFigure = Figure(facecolor='#444952')
        self.graphCanvas = FigureCanvas(self.graphFigure)
        self._build_axes()

        # Add graph widgets to layout for graph.
        graphVerticalBox = QtWidgets.QVBoxLayout()
        graphVerticalBox.addWidget(self.graphCanvas)
        graphWidget.setLayout(graphVerticalBox)

        # Animate the the graph with new data
        if self.animated:
            self.graphTimer = QtCore.QTimer(graphWidget)
            self.graphTimer.timeout.connect(self.graph_tick)
            self.graphTimer.start(1000)
        self.graph_draw()
        self.graphCanvas.mpl_connect('resize_event', self._fit_margins)

        return graphWidget

    def _build_axes(self):
        """Create axes and line artists once; later draws only update data."""
        self.graphFigure.clear()
        ax = self.graphAxes = self.graphFigure.add_subplot(111)
        self.rorAxes = ax.twinx()

        self.tempLine, = ax.plot([], [], color='#8ab71b', linewidth=2.5,
            label='Temperature')
        self.rorLine, = self.rorAxes.plot([], [], color='#e8a33d',
            linewidth=1.5, label='RoR')

        ax.set_ylabel('TEMPERATURE (°F)')
        ax.set_xlabel('TIME')
        self.rorAxes.set_ylabel('RoR (°F/min)')
        ax.xaxis.set_major_formatter(FuncFormatter(
            lambda s, _: '%02d:%02d' % divmod(int(max(s, 0)), 60)))
        ax.set_facecolor('#23252a')
        ax.grid(True, color='#ffffff', alpha=0.08, linewidth=0.8)
        for spine in list(ax.spines.values()) + list(self.rorAxes.spines.values()):
            spine.set_visible(False)

        ax.xaxis.label.set_color('white')
        ax.yaxis.label.set_color('#8ab71b')
        self.rorAxes.yaxis.label.set_color('#e8a33d')
        ax.tick_params(axis='x', colors='white')
        ax.tick_params(axis='y', colors='#8ab71b')
        self.rorAxes.tick_params(axis='y', colors='#e8a33d')

        legend = ax.legend([self.tempLine, self.rorLine],
            ['Temperature', 'RoR'], loc='lower left',
            bbox_to_anchor=(0, 1), ncols=2, frameon=False)
        for text in legend.get_texts():
            text.set_color('white')
        self._fit_margins()

    def _fit_margins(self, event=None):
        """Reserve fixed pixel margins so labels fit at any panel size."""
        width, height = self.graphCanvas.get_width_height()
        self.graphFigure.subplots_adjust(
            left=min(62 / max(width, 1), 0.3),
            right=1 - min(72 / max(width, 1), 0.3),
            bottom=min(48 / max(height, 1), 0.3),
            top=1 - min(34 / max(height, 1), 0.2))

    def graph_tick(self):
        # Only sample and redraw while a roast is running.
        if self.animatingMethod is not None and self.animatingMethod():
            self.updateMethod()
            self.graph_draw()

    def graph_draw(self):
        self.tempLine.set_data(self.graphXValueList, self.graphYValueList)
        self.rorLine.set_data(self.graphXValueList, self.rorValueList)
        # Sensible ranges while empty or nearly flat, growing with the data.
        temps = [t for t in self.graphYValueList if t == t] or [150, 450]
        rors = [r for r in self.rorValueList if r == r]
        span = max(self.graphXValueList[-1:] + [60])
        self.graphAxes.set_xlim(0, span)
        self.graphAxes.set_ylim(min(temps) - 10, max(temps) + 20)
        self.rorAxes.set_ylim(min(rors + [0]) * 1.1, max(rors + [20]) * 1.1)
        # Keep time ticks on round values, about five across the axis.
        step = next((s for s in (10, 15, 30, 60, 120, 180, 300)
                     if span / s <= 6), 600)
        self.graphAxes.xaxis.set_major_locator(MultipleLocator(step))

        self.graphCanvas.draw_idle()

    def append_x(self, xCoord):
        self.counter += 1
        self.graphXValueList.append(self.counter)
        self.rawValueList.append(xCoord)
        # Spike-reject the reading, then derive the rate-of-rise curve.
        smoothed = self.smoother.process(xCoord)
        self.graphYValueList.append(smoothed)
        self.rorValueList.append(self.rorTracker.add(self.counter, smoothed))

    def clear_graph(self):
        self.graphXValueList = []
        self.graphYValueList = []
        self.rawValueList = []
        self.rorValueList = []
        self.smoother.reset()
        self.rorTracker.reset()
        self.counter = 0
        self.graph_draw()

    def save_roast_graph(self):
        try:
            file_name = QtWidgets.QFileDialog.getSaveFileName(
                QtWidgets.QWidget(),
                'Save Roast Graph',
                os.path.expanduser('~/'),
                'Graph (*.png);;All Files (*)')
            self.graphFigure.savefig(
                file_name[0],
                bbox_inches='tight',
                facecolor='#23252a',
                edgecolor='black')
        except FileNotFoundError:
            # Occurs if file browser is canceled
            pass
        else:
            pass

    def write_csv(self, outfile):
        """Write raw readings plus the derived curves shown on the graph."""
        outfile.write("Seconds,Temperature,Smoothed,RoR\n")
        for sec, raw, smooth, ror in zip(self.graphXValueList,
                self.rawValueList, self.graphYValueList, self.rorValueList):
            outfile.write("{0},{1},{2},{3}\n".format(
                sec - self.graphXValueList[0], raw,
                "" if smooth != smooth else "%.2f" % smooth,
                "" if ror != ror else "%.2f" % ror))

    def save_roast_graph_csv(self):
        try:
            file_name = QtWidgets.QFileDialog.getSaveFileName(
                QtWidgets.QWidget(),
                'Save Roast Graph CSV',
                os.path.expanduser('~/'),
                'CSV (*.csv);;All Files (*)')
            with open(file_name[0], 'w') as outfile:
                self.write_csv(outfile)
        except FileNotFoundError:
            # Occurs if file browser is canceled
            pass
        else:
            pass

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
