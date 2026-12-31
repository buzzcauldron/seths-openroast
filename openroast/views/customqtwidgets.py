# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import bisect
import json
import logging
import os
import time

from openroast.qt import QtCore
from openroast.qt import QtWidgets

import matplotlib
import numpy as np
matplotlib.use('QtAgg')
# import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.figure import Figure
from matplotlib.patheffects import withStroke
from matplotlib.gridspec import GridSpec
from matplotlib.ticker import FixedLocator, FuncFormatter, MultipleLocator, NullLocator
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

from openroast import analysis
from openroast import projection
from openroast import roasters
from openroast import store
from openroast import utils
from openroast.views.graph3d import Roast3D
from openroast.views import vector
from openroast.views.vector import Panel

for _name in utils.FONTS:
    font_manager.fontManager.addfont(utils.get_resource_filename(_name))


WHITE, LIGHT, GRAY, DIM = '#ffffff', '#b0b0b0', '#808080', '#333333'
PASTEL = vector.PASTEL
NAN = float('nan')


def clock(seconds):
    return '%d:%02d' % divmod(int(max(seconds, 0)), 60)


class RoastGraphWidget():
    """Temperature and rate of rise over time, in two panels.

    The series differ in weight and dashes. Only the projected line has a color.
    """
    AUTOSAVE_SAMPLES = 60       # shorter roasts are not kept
    LEVELS_HIGH = 0.2           # of the graph, for heat and fan at 9
    EARLIER_ROASTS = 4          # in the 3D view
    VIEWS = ('STANDARD', 'DETAIL', '3D')

    def __init__(self, animated=False, updateMethod=None, animatingMethod=None):
        self.updateMethod = updateMethod
        self.animated = animated
        # Check if graph should continue to graph.
        self.animatingMethod = animatingMethod
        self.smoother = analysis.LiveSmoother()
        self.airSmoother = analysis.LiveSmoother()
        self.rorTracker = analysis.RorTracker()
        # of the sensor that controls the heat, if that is not the curve
        self.builtInTracker = analysis.RorTracker()
        self.reference = None           # (seconds, temperatures, events)
        self.reference_probe = False    # of a probe in the beans?
        self.view = 'DETAIL'
        self.length = analysis.LENGTH   # of the time axis, in seconds
        self.viewChanged = None         # called with the name of the view
        # Set by the owner: a new heat control like the roaster's, and what
        # earlier roasts of a bean showed.
        self.new_control = None
        self.manual = False             # the heat is set by hand
        self.roaster = None
        self.learned = None
        self.learning = None            # tells if they may be used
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
        self.airValueList = []
        self.notes = {}
        self.events = {}
        self.autosavePath = None
        self.smoother.reset()
        self.airSmoother.reset()
        self.rorTracker.reset()
        self.builtInTracker.reset()
        self.built_in_ror = NAN
        self._built_in = None           # latest reading of that sensor
        self.plan = []                  # [(end, target)], see set_plan()
        self._changed = False
        self._start_temp = NAN
        self.fans = []                  # for the last steps of the plan
        self.builtInValueList = []
        self.heatValueList = []
        self.fanValueList = []
        self._model = None
        self._probe = projection.Probe()
        self.score = projection.Score()
        self._projected, self._projected_for = [], None

    def create_graph(self):
        # Create the graph widget.
        graphWidget = Panel()
        graphWidget.setObjectName("graph")

        # DejaVu Sans fills in for characters the font lacks.
        matplotlib.rcParams['font.family'] = ['Openroast Mono', 'DejaVu Sans']
        matplotlib.rcParams['font.size'] = 10.
        self.graphFigure = Figure(facecolor='black')
        self.graphCanvas = FigureCanvas(self.graphFigure)
        self.phaseLabel = QtWidgets.QLabel()
        self.phaseLabel.setObjectName("phases")
        self.phaseLabel.setToolTip('Click to shade drying and browning')
        self.phaseLabel.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.phaseLabel.mousePressEvent = lambda _event: self.toggle_zones()
        self.readoutLabel = QtWidgets.QLabel()
        self._build_axes()

        # Add graph widgets to layout for graph.
        layout = QtWidgets.QVBoxLayout()
        layout.setSpacing(0)
        self.view3d = Roast3D()
        self._earlier = []
        self._titled = None             # the bean by the title of the recipe
        bottom = QtWidgets.QHBoxLayout()
        bottom.setSpacing(0)
        bottom.addWidget(self.phaseLabel, 1)
        self.viewButtons = {}
        group = QtWidgets.QButtonGroup(graphWidget)
        for name, text, tip in (
                ('STANDARD', 'STD', 'The temperature curve alone'),
                ('DETAIL', 'DETAIL', 'With target, events, projection and '
                                     'rate of rise'),
                ('3D', '3D', 'Flight plan: this roast among earlier ones')):
            button = QtWidgets.QPushButton(text)
            button.setObjectName("viewButton")
            button.setCheckable(True)
            button.setToolTip(tip)
            button.clicked.connect(
                lambda _checked=False, name=name: self.show_view(name))
            group.addButton(button)
            self.viewButtons[name] = button
            bottom.addWidget(button)
        self.viewButtons[self.view].setChecked(True)
        self.views = QtWidgets.QStackedWidget()
        self.views.addWidget(self.graphCanvas)
        self.views.addWidget(self.view3d)
        layout.addWidget(self.readoutLabel)
        layout.addWidget(self.views, 1)
        layout.addLayout(bottom)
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
            2, 1, sharex=True, gridspec_kw=dict(height_ratios=(5, 2)))
        self.referenceLine, = ax.plot([], [], color=GRAY, linewidth=1.5)
        self.targetLine, = ax.plot([], [], color=LIGHT, linewidth=1,
            linestyle=(0, (4, 3)))
        self.airLine, = ax.plot([], [], color=WHITE, linewidth=0.8)
        # The sensor that controls the heat, if two probes measure the rest.
        self.roasterLine, = ax.plot([], [], color=GRAY, linewidth=1)
        self.tempLine, = ax.plot([], [], color=WHITE, linewidth=1.6)
        # Heat and fan, 0 to 9, along the bottom of the graph.
        self.heatLine, self.fanLine = (ax.plot(
            [], [], color=LIGHT, linewidth=1.1, linestyle=style, zorder=1.8,
            drawstyle='steps-post', transform=ax.get_xaxis_transform())[0]
            for style in ('-', (0, (1, 2))))
        self.projectedLine, = ax.plot([], [], color=PASTEL, linewidth=1.6,
            zorder=1.9)
        # a sight on the latest reading
        self.sight, = ax.plot([], [], color=WHITE, marker='s', markersize=11,
            markerfacecolor='none', markeredgewidth=0.9, linestyle='none')
        self.roasterMark, = ax.plot([], [], color=GRAY, marker='^',
            markersize=8, markerfacecolor='none', markeredgewidth=0.9,
            linestyle='none')
        self.sightCross, = ax.plot([], [], color=WHITE, marker='+',
            markersize=20, markeredgewidth=0.7, linestyle='none')
        self.rorLine, = ror.plot([], [], color=WHITE, linewidth=1.2)
        self.hoverLines = [a.axvline(0, color=LIGHT, linewidth=1, visible=False)
                           for a in (ax, ror)]

        self._places = {'DETAIL': ax.get_subplotspec(),
                        'STANDARD': GridSpec(1, 1, figure=self.graphFigure)[0]}

        for a, title in ((ax, '\u00b0F'),
                         (ror, 'RATE OF RISE \u00b0F/MIN')):
            a.set_title(title, loc='left', color=LIGHT, fontsize=10, pad=4)
            a.set_facecolor('black')
            a.grid(True, color=DIM, linewidth=1)
            a.set_axisbelow(True)
            a.tick_params(colors=LIGHT, length=0)
            for name, spine in a.spines.items():
                spine.set_visible(name == 'bottom')
                spine.set_color(GRAY)
        ror.set_yscale('function', functions=(
            np.vectorize(analysis.squeeze, otypes=[float]),
            np.vectorize(analysis.unsqueeze, otypes=[float])))
        ror.set_ylim(*analysis.RATES)
        ror.yaxis.set_major_locator(FixedLocator((-200, 0, 50, 200)))
        ror.yaxis.set_major_formatter(FuncFormatter(lambda r, _: '%d' % r))
        ror.yaxis.set_minor_locator(NullLocator())
        ror.xaxis.set_major_formatter(FuncFormatter(lambda s, _: clock(s)))
        self._fit_margins()

    def _legend(self):
        """Name the lines that are there."""
        detail = self.view != 'STANDARD'
        named = detail and self.two_probes and self.graphXValueList
        entries = [(line, name) for line, name, there in (
            # With two probes the names are at the ends of the curves.
            (self.tempLine, 'BEANS', not named),
            (self.airLine, 'AIR', detail and self._has_air() and not named),
            (self.targetLine, 'TARGET', detail and self.plan),
            (self.projectedLine, 'PROJECTED', detail and
             len(self.projectedLine.get_xdata())),
            (self.referenceLine, 'REF', self.reference),
            (self.heatLine, 'HEAT', self._levels_shown()),
            (self.fanLine, 'FAN', self._levels_shown())) if there]
        old = self.graphAxes.get_legend()
        if old and [t.get_text() for t in old.get_texts()] == [
                name for _, name in entries]:
            return
        if not entries:
            if old:
                old.remove()
            return
        self.graphAxes.legend(*zip(*entries), loc='lower right',
            bbox_to_anchor=(1, 1), ncols=7, frameon=False, borderaxespad=0,
            borderpad=0.1, columnspacing=0.8, handlelength=1.3, handletextpad=0.3,
            fontsize=10, labelcolor=WHITE)

    def _levels_shown(self):
        return (self.view == 'DETAIL' and roasters.levels() and
                bool(self.graphXValueList))

    @property
    def two_probes(self):
        """Were there two in this roast, besides the roaster's sensor?"""
        return self.notes.get('probes') == 2

    _order = ()                 # of the names on the curves, from below

    def _own_curve(self):
        """Of the roaster's sensor, averaged: it swings."""
        return analysis.even([NAN if t is None else t for t in
                              self.builtInValueList], 10)

    def _name_curves(self):
        """Each with its latest value, on the side where there is room."""
        if (self.view != 'DETAIL' or not self.two_probes or
                not self.graphXValueList):
            return
        ax, now = self.graphAxes, self.graphXValueList[-1]
        low, high = ax.get_ylim()
        box = ax.get_window_extent()
        points = 72.0 / self.graphFigure.dpi
        unit = box.height * points / (high - low)       # points per degree
        left = (1 - now / ax.get_xlim()[1]) * box.width * points < 85
        values = {name: value for name, value in (
            ('BEANS', self.graphYValueList[-1]), ('AIR', self.airValueList[-1]),
            ('ROASTER', self._own_curve()[-1])) if value == value}
        self._order = analysis.in_order(self._order, values)
        # The lowest below its line and the highest above: the lines go on from
        # there, and the target is close to that of the roaster.
        found = []
        for i, name in enumerate(self._order):
            aside = 0
            if i == 0:
                aside = -14
            elif i == len(self._order) - 1:
                aside = 24 if name == 'ROASTER' else 14
            found.append((values[name] * unit + aside, values[name], name))
        at = float('-inf')
        for place, value, name in found:
            at = max(place, at + 13)
            self._marks.append(ax.annotate(
                '%s %.0f' % (name, value), (now, value),
                xytext=(-9 if left else 9, at - value * unit),
                textcoords='offset points', ha='right' if left else 'left',
                va='center', fontsize=10, color=WHITE, zorder=5,
                path_effects=[withStroke(linewidth=3, foreground='black')]))

    def _has_air(self):
        return any(t == t for t in self.airValueList)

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
        # no room for it beside the legend; the readout has the unit too
        self.graphAxes.set_title(
            '\u00b0F' if width >= 440 else '', loc='left', color=LIGHT,
            fontsize=10, pad=4)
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

    def set_plan(self, ahead, temp=NAN):
        """The rest of the roast: [(seconds, target or None to cool,
        fan)]. Call it
        as often as you like, the target line stays unless the plan changed.
        temp: where a roast that has not begun would start."""
        now = self.graphXValueList[-1] if self.graphXValueList else 0
        if not now and self._start_temp != temp:
            self._projected_for = None
        self._start_temp, end, plan, fans = temp, now, [], []
        for seconds, target, fan in ahead:
            end += seconds
            if seconds > 0:
                plan.append((end, target))
                fans.append(fan)
        self.fans = fans
        if analysis.same_plan(self.plan, plan, now):
            self._changed = False
            return
        # The section timer changes step and time one after the other: wait
        # until it is seen twice.
        if self.plan and now and not self._changed:
            self._changed = True
            return
        self._changed = False
        past = analysis.runs(self.targetValueList)
        if past and plan and past[-1][1] == plan[0][1]:
            past.pop()
        self.plan = past + plan
        self.score.forget()
        self._projected_for = None
        self.graph_draw()

    def _target_steps(self):
        """The target line: all of the recipe, from the beginning."""
        x, y, start = [], [], 0
        for end, target in self.plan:
            value = NAN if target is None or self.manual and (
                end > (self.graphXValueList or [0])[-1]) else target
            x += [start, end]
            y += [value, value]
            start = end
        return x, y

    def _model_now(self):
        """The model of this roast. It begins with what earlier ones showed."""
        bean = self.notes.get('bean')
        # The bean can still be chosen until the roast begins.
        if self._model is None or (self._model.x is None and
                                   bean != self._model_bean):
            self._model_bean = bean
            learned = settings = None
            if self.learning and self.learning():
                learned = self.learned(bean, self.new_control, self.roaster)
                settings = store.projection_settings(self.roaster)
            self._model = projection.Pair(
                self.new_control() if self.new_control else None, learned,
                settings)
        return self._model

    def _project(self):
        """Project the rest of the roast, once for each reading: [(second,
        temperature, rate)] in self._projected."""
        now = self.graphXValueList[-1] if self.graphXValueList else 0
        ahead, start = [], now
        for (end, target), fan in zip(self.plan[-len(self.fans):], self.fans):
            if end > start:
                ahead.append((end - start, target, fan))
                start = end
        self._projected = []
        if not ahead or not now and self._start_temp != self._start_temp:
            return
        try:
            points = self._model_now().project(
                [step[:2] for step in ahead], [step[2] for step in ahead],
                self._start_temp, analysis.TEMPS[0])
        except Exception:
            logging.exception('there is no projection')
            return
        if not points:
            return
        if now:
            # The curve may be of another sensor than the control has.
            shift = self._probe.shift(points)
            points = [(s, t + d) for (s, t), d in zip(points, shift)]
        ahead = projection.Score.AHEAD
        if now and len(points) > ahead and ahead <= sum(
                s[0] for s in self._until_drop()):
            self.score.expect(now + ahead, points[ahead][1])
        points = points[::3] + points[-1:]
        self._projected = [
            (now + s, t, (t - points[max(0, i - 1)][1]) * 60 /
             max(1, s - points[max(0, i - 1)][0]))
            for i, (s, t) in enumerate(points)]
        if len(self._projected) > 1:
            self._projected[0] = self._projected[0][:2] + self._projected[1][2:]

    def _until_drop(self):
        """[(seconds, target)] that are left of the heat."""
        start = self.graphXValueList[-1] if self.graphXValueList else 0
        left = []
        for end, target in self.plan:
            if end > start:
                if target is None:
                    break
                left.append((end - start, target))
                start = end
        return left

    def graph_draw(self):
        x = self.graphXValueList
        if self._projected_for != self.counter:
            self._projected_for = self.counter
            self._project()
        even = analysis.even            # the readout has the real values
        self.tempLine.set_data(x, even(self.graphYValueList))
        self.targetLine.set_data(*self._target_steps())
        for mark in (self.sight, self.sightCross):
            mark.set_data(x[-1:], self.graphYValueList[-1:])
        self.airLine.set_data(x, even(self.airValueList))
        own = self._own_curve() if self.two_probes else []
        self.roasterLine.set_data(x if own else [], own)
        self.roasterMark.set_data(x[-1:] if own else [], own[-1:])
        self.rorLine.set_data(x, even(self.rorValueList, 12))
        self._draw_levels()
        ref_x, ref_y = self._aligned_reference() if self.reference else ([], [])
        self.referenceLine.set_data(ref_x, even(ref_y))

        projected = self._projected
        self.projectedLine.set_data([p[0] for p in projected], [p[1] for p in projected])

        # The axes stay, unless a value would be outside.
        shown = [self.graphYValueList, ref_y]
        if self.view != 'STANDARD':
            shown += [self._target_steps()[1], self.airValueList, own]
        temps = [t for values in shown for t in values if t == t]
        self.graphAxes.set_xlim(0, self._time_end())
        self.graphAxes.set_ylim(
            analysis.axis_start(analysis.TEMPS[0], temps, 50) - 5,
            analysis.axis_end(analysis.TEMPS[1], temps, 50) + 5)
        self._set_time_ticks()
        self._draw_events()
        self._name_curves()
        self._legend()
        self._update_labels()
        self._update_3d()
        self.graphCanvas.draw_idle()

    def show_view(self, name):
        """One of VIEWS."""
        self.view = name
        self.viewButtons[name].setChecked(True)
        if name == '3D':
            self._earlier = self._read_earlier()
        else:
            detail = name == 'DETAIL'
            self.graphAxes.set_subplotspec(self._places[name])
            self.graphAxes.tick_params(labelbottom=not detail)
            self.rorAxes.set_visible(detail)
            for line in (self.targetLine, self.airLine, self.projectedLine,
                         self.roasterLine, self.roasterMark,
                         self.sight, self.sightCross):
                line.set_visible(detail)
            self._fit_margins()
        self.views.setCurrentIndex(1 if name == '3D' else 0)
        self.graph_draw()
        if self.viewChanged:
            self.viewChanged(name)

    def _read_earlier(self):
        """The latest saved roasts of this bean, without the current one.
        None if the bean is not known: others would say nothing about it."""
        folder, found = self.roasts_folder(), []
        bean = store.bean_of(self.notes)
        if not bean:
            return []
        try:
            names = sorted(os.listdir(folder), reverse=True)
        except OSError:
            return []
        for name in names:
            path = os.path.join(folder, name)
            if not name.endswith('.csv') or path == self.autosavePath:
                continue
            if not os.path.exists(store.notes_path(path)):
                continue
            notes = store.read_notes(path)
            if not store.same_bean(store.bean_of(notes), bean):
                continue
            try:
                seconds, temps, events = analysis.read_roast(path)
                probes = notes.get('probes')
                more = (analysis.read_sensors(path, seconds) if probes == 2
                        else ((), ()))
            except analysis.UNREADABLE:
                continue
            # 2026-12-28_14-05-09.csv is shown as 12-28 14:05
            found.append((name[5:16].replace('_', ' ')[:8] + ':' + name[14:16],
                          seconds, temps, events, bool(probes)) + more)
            if len(found) == self.EARLIER_ROASTS:
                break
        return found

    def _update_3d(self):
        if self.view == '3D':
            others = list(self._earlier)
            if self.reference:
                seconds, temps = self._aligned_reference()
                shift = seconds[0] - self.reference[0][0]
                others.insert(0, ('REF', seconds, temps, {
                    name: at + shift
                    for name, at in self.reference[2].items()},
                    self.reference_probe, (), ()))
            self.view3d.set_roasts(
                (self.graphXValueList, self.graphYValueList, self.events),
                others, self._time_end(), self._projected,
                self._target_steps(),
                self.airValueList if self.two_probes else (),
                self._own_curve() if self.two_probes else (),
                bool(self.notes.get('probes')))

    def set_recipe(self, title):
        """The recipe that was loaded. A bean typed in the notes stays."""
        self.notes.pop('recipe', None)
        if self.notes.get('bean') in (None, '', self._titled):
            self.notes.pop('bean', None)
            self._titled = store.bean_in(title)
            if self._titled:
                self.notes['bean'] = self._titled
        if title:
            self.notes['recipe'] = title
        if self.view == '3D':
            self._earlier = self._read_earlier()
        self.forget_model()

    def forget_model(self):
        """The settings were changed. A roast under way keeps its model."""
        if not self.counter:
            self._model = self._projected_for = None
            self.graph_draw()

    def use_control(self, level=None):
        """The heat is set by hand, or by the roaster's control again."""
        self.manual = level is not None
        if self._model is not None and self.new_control:
            self._model.use(self.new_control() if level is None else
                            projection.Held(level))
        self._projected_for = None
        self.graph_draw()

    def set_length(self, seconds):
        """Make room for a recipe of that length."""
        self.length = max(analysis.LENGTH, -(-seconds // 60) * 60)
        self.graph_draw()

    def _time_end(self):
        ends = self.graphXValueList[-1:]
        if self.reference:
            ends = ends + self._aligned_reference()[0][-1:]
        if self.plan and self.plan[-1][0] > self.length + 30:
            ends = ends + [self.plan[-1][0]]        # made longer by hand
        return analysis.axis_end(self.length, ends, 120)

    def toggle_levels(self):
        roasters.save_levels(not roasters.levels())
        self.graph_draw()

    def _draw_levels(self):
        for line, values, reach in (
                # The thermostat changes the heat every two seconds.
                (self.heatLine, self.heatValueList,
                 2 if self.notes.get('manual') else 10),
                (self.fanLine, self.fanValueList, 0)):
            shown = self._levels_shown()
            line.set_data(self.graphXValueList if shown else [], [
                v / 9.0 * self.LEVELS_HIGH for v in analysis.even(
                    [NAN if v is None else v for v in values], reach)]
                if shown else [])

    def toggle_zones(self):
        roasters.save_zones(not roasters.zones())
        self.graph_draw()

    def _draw_events(self):
        for artist in self._marks:
            artist.remove()
        self._marks = []
        if self.view == 'STANDARD':
            return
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
                fontsize=10, color=WHITE, annotation_clip=True))
        if self.graphXValueList and roasters.zones():
            for (_, begin, end), alpha in zip(analysis.zones(
                    self.events, self.graphXValueList[-1]), (0.05, 0.11)):
                self._marks.append(self.graphAxes.axvspan(
                    begin, end, color=WHITE, alpha=alpha, linewidth=0))
        crack = self.events.get('1C START')
        if crack is not None and self.graphXValueList:
            end = self.events.get('DROP', self.graphXValueList[-1])
            self._marks.append(self.graphAxes.axvspan(
                crack, end, color=WHITE, linewidth=0,
                alpha=0.19 if roasters.zones() else 0.12))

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
            air = self._value(self.airValueList, at)
            if air == air and self.two_probes:
                if temp == temp:        # how much hotter than the beans
                    text += '   AIR %+.0f\u00b0' % (air - temp)
            elif air == air:
                text += '   AIR %.0f\u00b0' % air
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

    def append_x(self, xCoord, target=NAN, air=None, built_in=None, heat=None,
                 fan=None):
        """built_in is the reading of the roaster's own sensor, heat the level
        of the heater."""
        self.counter += 1
        self.graphXValueList.append(self.counter)
        self.rawValueList.append(xCoord)
        self.targetValueList.append(target)
        self._built_in = built_in
        if built_in is not None:
            self.built_in_ror = self.builtInTracker.add(self.counter, built_in)
        self.airValueList.append(self.airSmoother.process(air))
        # Spike-reject the reading, then derive the rate-of-rise curve.
        smoothed = self.smoother.process(xCoord)
        self.graphYValueList.append(smoothed)
        self.rorValueList.append(self.rorTracker.add(self.counter, smoothed))
        controlled = xCoord if built_in is None else built_in
        self.builtInValueList.append(controlled)
        self.heatValueList.append(heat)
        self.fanValueList.append(fan)
        self._probe.add(smoothed, controlled)
        # The projection is a help. It must never stop the graph or the alarms.
        try:
            self._model_now().add(
                controlled, target if target == target else None, fan, heat)
        except Exception:
            logging.exception('the projection failed')
        if 'DROP' not in self.events:
            self.score.check(self.counter, smoothed)

    def dump(self):
        """What restore() needs."""
        return dict(raw=self.rawValueList, target=self.targetValueList,
                    built_in=self.builtInValueList, heat=self.heatValueList,
                    fan=self.fanValueList,
                    air=self.airValueList, events=self.events,
                    notes=self.notes, length=self.length,
                    path=self.autosavePath)

    def restore(self, dump, gap):
        """Go on with a graph, after gap seconds without readings."""
        self._reset()
        self.notes = dict(dump['notes'])
        for values in zip(dump['raw'], dump['target'], dump['air'],
                          dump['built_in'], dump['heat'], dump['fan']):
            self.append_x(*values)
        self.events = dict(dump['events'])
        for _ in range(int(gap)):
            self.append_x(None)
        self.length = dump['length']
        self.plan = analysis.runs(self.targetValueList)
        if dump['path'] and os.path.exists(dump['path']):
            self.autosavePath = dump['path']    # it is the same roast
        self.graph_draw()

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
        # Notes written before the roast are for the one to come.
        notes = {} if self.graphXValueList else self.notes
        self._reset()
        self.notes = notes
        if self.view == '3D':
            self._earlier = self._read_earlier()
        self.graph_draw()

    # -- files ----------------------------------------------------------------

    @staticmethod
    def roasts_folder():
        return store.roasts_folder()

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
            score = self.score.result()
            if score:
                self.notes['projected'] = score
            if self.roaster:
                self.notes['roaster'] = self.roaster
            if self.notes or os.path.exists(
                    store.notes_path(self.autosavePath)):
                store.write_notes(self.autosavePath, self.notes)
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
        outfile.write("Seconds,Temperature,Smoothed,RoR,Target,Event,"
                      "Air,Sensor,Heat,Fan\n")
        for sec, raw, smooth, ror, target, air, sensor, heat, fan in zip(
                self.graphXValueList, self.rawValueList, self.graphYValueList,
                self.rorValueList, self.targetValueList,
                self.airValueList, self.builtInValueList, self.heatValueList,
                self.fanValueList):
            outfile.write("{0},{1},{2},{3},{4},{5},{6},{7},{8},{9}\n".format(
                sec - self.graphXValueList[0],
                '' if raw is None else raw, number(smooth), number(ror),
                '' if target != target else target,
                '+'.join(names.get(sec, [])), number(air),
                *('' if v is None else v for v in (sensor, heat, fan))))

    def save_roast_graph_csv(self):
        file_name = QtWidgets.QFileDialog.getSaveFileName(
            self.widget, 'Save Roast Graph CSV', os.path.expanduser('~/'),
            'CSV (*.csv);;All Files (*)')[0]
        if file_name:
            with open(file_name, 'w', encoding='utf-8') as outfile:
                self.write_csv(outfile)

    def load_reference(self, file_name):
        seconds, temps, events = analysis.read_roast(file_name)
        # Files count from 0, the graph from 1.
        self.reference = ([s + 1 for s in seconds], temps,
                          {name: s + 1 for name, s in events.items()})
        self.reference_probe = bool(
            os.path.exists(store.notes_path(file_name)) and
            store.read_notes(file_name).get('probes'))
        self.graph_draw()

    def open_reference(self):
        folder = self.roasts_folder()
        file_name = QtWidgets.QFileDialog.getOpenFileName(
            self.widget, 'Open Reference Roast',
            folder if os.path.isdir(folder) else os.path.expanduser('~/'),
            'Roasts (*.csv *.alog);;All Files (*)')[0]
        if file_name:
            self.try_reference(file_name)

    def try_reference(self, file_name):
        """Load it or say that it is not usable. Returns if it is loaded."""
        try:
            self.load_reference(file_name)
            return True
        except analysis.UNREADABLE:
            QtWidgets.QMessageBox.warning(self.widget, 'Roast not usable',
                '%s is not a roast saved by Openroast or Artisan.' %
                os.path.basename(file_name))
            return False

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
