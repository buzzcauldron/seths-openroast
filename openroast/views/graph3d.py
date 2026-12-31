# -*- coding: utf-8 -*-
# Released under GPLv3
"""A flight plan: each roast is a path through time, temperature and
rate of rise."""
import math

from openroast import analysis
from openroast.qt import QtCore, QtGui
from openroast.views import vector

FACING, PITCH = -24.0, 15.0
FASTEST = 100           # deg F/min, the front edge
CAMERA = 4.0            # distance; the scene is about 2 wide
PIXEL = 2               # size of the drawn pixels
POINTS = 120            # per path
CALM = 60               # seconds to each side the rate is averaged over
EVERY = 5               # seconds between the points of the target
WIDE = 0.45             # half the width of the grid
BEANS, AIR, ROASTER = '#cfa676', '#8fc1f5', '#f59a9a'
# The latest roast is white with names in these colors, the earlier ones have:
PAST = {BEANS: '#a8875f', AIR: '#6f97c2', ROASTER: '#c07a7a'}
BRIGHT = {BEANS: 255, AIR: 201, ROASTER: 200}   # which name comes first


class Roast3D(vector.Drawing):
    """Time runs along the grid, temperature up, the rate of rise across it.
    While cooling a path falls along the edge of the grid.

    Drawn with QPainter and not with OpenGL: a crash in a graphics driver would
    end the program in the middle of a roast.
    """

    def __init__(self):
        super(Roast3D, self).__init__()
        self.yaw, self.pitch = FACING, PITCH
        self._drag = None
        self._cache = {}
        self._now = None            # (path, waypoints) of the current roast
        self._others = []           # [(name, path, waypoints)]
        self._sensors = []          # of each: (color of its path, air, roaster)
        self._projected, self._target = [], []
        self._air = []              # beside the current path
        self._roaster = []          # its own sensor, which follows the target
        self._target_for = None
        self._probe = False
        self.setToolTip('Time, temperature and rate of rise (two-minute '
                        'average). Drag to turn, '
                        'double-click to turn back.')

    # -- data -----------------------------------------------------------------

    @staticmethod
    def path(seconds, temps, events):
        """([(second, temperature, rate)] until the drop, {event: point},
        the same as the first for the cooling)."""
        tracker, points, cooling = analysis.RorTracker(), [], []
        end = events.get('DROP', float('inf'))
        for second, temp in zip(seconds, temps):
            rate = tracker.add(second, temp)
            if temp != temp:
                continue
            if second > end:
                # Along the edge for no rise: how fast it falls would need
                # more room than all the rest.
                cooling.append((second, temp, 0.0))
                continue
            points.append((second, temp, rate))
        points = Roast3D.calm(Roast3D.calm(points))
        temps = analysis.even([t for _, t, _ in points], 10)
        points = [(s, t, r) for (s, _, r), t in zip(points, temps)]
        marks = {}
        for name, at in events.items():
            point = next((p for p in points if p[0] >= at), None)
            if point:
                marks[name] = point
        step = max(1, len(points) // POINTS)
        return points[::step] + points[-1:], marks, cooling[::4] + cooling[-1:]

    @staticmethod
    def calm(points):
        """Average the rate over two minutes. It jumps at every step of a
        recipe, and the path would swing from side to side."""
        # The rate is not known at first: begin with the first one that is.
        last = next((r for _, _, r in points if r == r), 0.0)
        sums = [0.0]
        for _, _, rate in points:
            last = rate if rate == rate else last
            sums.append(sums[-1] + last)
        result, a, b = [], 0, 0
        for second, temp, _ in points:
            while points[a][0] < second - CALM:
                a += 1
            while b < len(points) and points[b][0] <= second + CALM:
                b += 1
            result.append((second, temp, (sums[b] - sums[a]) / (b - a)))
        return result

    @staticmethod
    def target_path(seconds, temps):
        """The target line as a path with its own rate of rise, evened out
        over its steps: they have no rate but none or endless."""
        steps = [(s, t) for s, t in zip(seconds, temps) if t == t]
        if len(steps) < 2 or steps[-1][0] - steps[0][0] < 2 * EVERY:
            return []
        first, last = steps[0][0], steps[-1][0]
        line, i = [], 0
        for n in range(int((last - first) / EVERY) + 1):
            while i + 1 < len(steps) and steps[i + 1][0] <= first + n * EVERY:
                i += 1
            line.append(steps[i][1])
        # A window that gets shorter at the ends keeps them where they are.
        for _ in range(2):
            sums = [0.0]
            for t in line:
                sums.append(sums[-1] + t)
            line = [(sums[i + w + 1] - sums[i - w]) / (2 * w + 1)
                    for i in range(len(line))
                    for w in (min(CALM // EVERY, i, len(line) - 1 - i),)]
        points = [(first + n * EVERY, t,
                   (line[min(n + 1, len(line) - 1)] - line[max(n - 1, 0)]) * 60 /
                   EVERY / (min(n + 1, len(line) - 1) - max(n - 1, 0)))
                  for n, t in enumerate(line)]
        return Roast3D.calm(points)

    @staticmethod
    def _beside(path, seconds, air):
        """It has the place of the beans in time and rate, so what is between
        the two is how much hotter it is."""
        if len(air) != len(seconds):
            return []
        temps = dict(zip(seconds, analysis.even(list(air), 10)))
        return [(s, temps[s], r) for s, _, r in path if temps[s] == temps[s]]

    @staticmethod
    def _own(seconds, roaster, events):
        """This one has a rate of its own: on the target it is on that line."""
        if len(roaster) != len(seconds):
            return []
        return Roast3D.path(seconds, roaster, {
            name: at for name, at in events.items() if name == 'DROP'})[0]

    def set_roasts(self, current, others, end, projected=(), target=((), ()),
                   air=(), roaster=(), probe=False):
        """current: (seconds, temperatures, events). others: the same after a
        name, if it is of a probe in the beans, and its air and roaster. end: of the time axis. projected: [(second, temperature, rate)], the
        projected rest. target: (seconds, temperatures), the target line. air and
        roaster: temperatures of these sensors, for each of the current seconds.
        probe: is the current one of a probe in the beans?"""
        self._probe = probe
        cache = {}
        self._others = []
        self._sensors = []
        for name, seconds, temps, events, probe, warm, own in others:
            key = name, len(seconds), seconds[0]
            if key not in self._cache:
                path = self.path(seconds, temps, events)
                self._cache[key] = path, (
                    BEANS if probe else ROASTER,
                    self._beside(path[0], seconds, warm),
                    self._own(seconds, own, events))
            cache[key] = self._cache[key]
            if len(cache[key][0][0]) > 1:
                self._others.append((name,) + cache[key][0])
                self._sensors.append(cache[key][1])
        self._cache = cache
        path = self.path(*current)
        self._now = path if len(path[0]) > 1 else None
        self._air = self._roaster = []
        if self._now:
            self._air = self._beside(path[0], current[0], air)
            self._roaster = self._own(current[0], roaster, current[2])
        if self._target_for != target:
            self._target_for = target
            self._target = self.target_path(*target)
        self._projected = self._calm_projected(projected)
        self._scale(end)
        self.update()

    def _calm_projected(self, projected):
        """Goes on from the averaged rate, and cools along the edge."""
        end = next((i for i, (a, b) in enumerate(zip(projected, projected[1:]))
                    if b[2] < -60), len(projected))
        roast = Roast3D.calm(Roast3D.calm(projected[:end])) if end else []
        if roast and self._now:
            path, _, cooling = self._now
            shift = (0.0 if cooling else path[-1][2]) - roast[0][2]
            roast = [(s, t, r + shift * math.exp((projected[0][0] - s) / 60.0))
                     for s, t, r in roast]
        return roast + [(s, t, 0.0) for s, t, _ in projected[end:]]

    def _scale(self, end):
        """The axes stay, unless a value would be outside."""
        paths = [other[1] + other[3] for other in self._others] + [
            air + own for _, air, own in self._sensors] + [
            self._now[0] + self._now[2] + self._air + self._roaster if self._now else []]
        temps = [t for path in paths for _, t, _ in path]
        self.minutes = end / 60.0
        self.low = analysis.axis_start(analysis.TEMPS[0], temps, 50)
        self.high = analysis.axis_end(analysis.TEMPS[1], temps, 50)
        self.fastest = FASTEST

    def _place(self, point):
        second, temp, rate = point
        return (2 * second / 60.0 / self.minutes - 1,
                1.05 * (temp - self.low) / (self.high - self.low),
                # Slow is at the back: as a roast slows down it goes up on the
                # screen, like its temperature, and not against it.
                2 * WIDE * min(1, max(0, rate / self.fastest)) - WIDE)

    # -- moving ---------------------------------------------------------------

    def mousePressEvent(self, event):
        self._drag = event.position()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            moved = event.position() - self._drag
            self._drag = event.position()
            self.yaw = (self.yaw + moved.x() * 0.5) % 360
            self.pitch = min(80, max(5, self.pitch + moved.y() * 0.5))
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self.yaw, self.pitch = FACING, PITCH
        self.update()

    # -- drawing --------------------------------------------------------------

    def _projection(self):
        """Return a function from the scene to the coarse picture."""
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        cy, sy, cp, sp = (math.cos(yaw), math.sin(yaw),
                          math.cos(pitch), math.sin(pitch))
        size = min(self.width() * 1.18, self.height() * 2.2) / PIXEL
        mid_x, mid_y = self.width() / 2.0 / PIXEL, self.height() / 2.0 / PIXEL

        def project(x, y, z):
            y -= 0.42
            across, away = x * cy + z * sy, z * cy - x * sy
            up, near = y * cp - away * sp, y * sp + away * cp
            scale = size / (CAMERA - near)
            return QtCore.QPointF(mid_x + across * scale, mid_y - up * scale)
        return project

    def draw(self, painter):
        if self._now is None and not self._others and not self._projected:
            painter.setPen(vector.pen(176))
            painter.setFont(QtGui.QFont(vector.FONT, 11))
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter,
                             'NO ROASTS YET')
            return
        # The grid in a coarse picture, the roasts and texts sharp on top.
        picture = QtGui.QImage(max(1, self.width() // PIXEL),
                               max(1, self.height() // PIXEL),
                               QtGui.QImage.Format.Format_RGB32)
        picture.fill(0)
        texts = []
        lines = QtGui.QPainter(picture)
        try:
            self._draw_grid(lines, self._projection(), texts)
        finally:
            lines.end()
        painter.setRenderHint(
            QtGui.QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawImage(QtCore.QRectF(0, 0, picture.width() * PIXEL,
                                        picture.height() * PIXEL), picture)
        painter.save()
        painter.scale(PIXEL, PIXEL)
        self._draw_roasts(painter, texts)
        painter.restore()
        painter.setFont(QtGui.QFont(vector.FONT, 11))
        # Bright ones first; what would cover them is left out at this angle.
        taken, metrics = [], painter.fontMetrics()
        for at, dx, dy, text, level in sorted(
                texts, key=lambda t: -BRIGHT.get(t[4], t[4])):
            at = at * PIXEL + QtCore.QPointF(dx, dy)
            box = QtCore.QRectF(at.x(), at.y() - metrics.ascent(),
                                metrics.horizontalAdvance(text),
                                metrics.height())
            if any(box.intersects(other) for other in taken):
                continue
            taken.append(box)
            pen = vector.pen(255 if isinstance(level, str) else level)
            if isinstance(level, str):
                pen.setColor(QtGui.QColor(level))
            painter.setPen(pen)
            painter.drawText(at, text)

    def _draw_roasts(self, painter, texts):
        project = self._projection()

        def spot(point):
            return project(*self._place(point))

        def ground(point):
            x, _, z = self._place(point)
            return project(x, 0, z)

        def line(points, level, dashes=None, color=None):
            pen = vector.pen(level, 0.7)
            if color:
                pen = vector.pen(level, 1.0)
                pen.setColor(QtGui.QColor(color))
            if dashes:
                pen.setDashPattern(dashes)
            painter.setPen(pen)
            painter.drawPolyline(QtGui.QPolygonF(points))

        for i, (name, path, marks, cooling) in enumerate(self._others):
            level = 175 if name == 'REF' else max(75, 125 - 12 * i)
            color, air, own = self._sensors[i]
            for points, of in ((own, ROASTER), (air, AIR)):
                if len(points) > 1:
                    line([spot(p) for p in points], level, color=PAST[of])
            if name != 'REF':
                color = PAST[color]
            line([spot(p) for p in path + cooling], level, color=color)
            if '1C START' in marks:         # where the first crack was
                at = spot(marks['1C START'])
                painter.drawRect(QtCore.QRectF(at.x() - 1.5, at.y() - 1.5, 3, 3))
            if name == 'REF':
                texts.append((spot(path[-1]), 6, 4, 'REF', level))
        if self._target:
            line([ground(p) for p in self._target], 60, [4, 3])
            line([spot(p) for p in self._target], 150, [4, 3])
            texts.append((spot(self._target[-1]), 6, -6, 'TARGET', 150))
        if len(self._projected) > 1:
            pen = vector.pen(255, 0.9)
            pen.setColor(QtGui.QColor(vector.PASTEL).darker(230))
            painter.setPen(pen)
            painter.drawPolyline(QtGui.QPolygonF(
                [ground(p) for p in self._projected]))
            pen.setColor(QtGui.QColor(vector.PASTEL))
            painter.setPen(pen)
            painter.drawPolyline(QtGui.QPolygonF(
                [spot(p) for p in self._projected]))
        if self._now is None:
            return

        path, marks, cooling = self._now
        line([ground(p) for p in path], 90)         # the shadow
        if len(self._roaster) > 1:
            line([spot(p) for p in self._roaster], 220)
            texts.append((spot(self._roaster[-1]), 18, -30, 'ROASTER %.0f\u00b0' %
                          self._roaster[-1][1], ROASTER))
        if len(self._air) > 1:
            beans, minute = {p[0]: p for p in path}, 0
            for point in self._air:             # a rung for each minute
                if point[0] >= minute * 60:
                    minute = int(point[0] // 60) + 1
                    line([spot(beans[point[0]]), spot(point)], 85)
            line([spot(p) for p in self._air], 220)
            above = self._air[-1][1] >= path[-1][1]
            texts.append((spot(self._air[-1]), 18, -14 if above else 40,
                          'AIR %.0f\u00b0' % self._air[-1][1], AIR))
        pen = vector.pen(255, 1.4)
        painter.setPen(pen)
        painter.drawPolyline(QtGui.QPolygonF([spot(p) for p in path]))
        if cooling:
            line([spot(p) for p in path[-1:] + cooling], 200)
        for name, point in marks.items():
            at = spot(point)
            line([at, ground(point)], 150, [1, 2])
            painter.setPen(vector.pen(255, 0.7))
            painter.setBrush(vector.gray(0))
            painter.drawPolygon(QtGui.QPolygonF([
                at + QtCore.QPointF(*p) for p in ((0, -4), (4, 0), (0, 4),
                                                  (-4, 0))]))
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            texts.append((at, 6, -16, '%s %.0f\u00b0' % (name, point[1]), 200))

        now = (path + cooling)[-1]
        painter.setPen(vector.pen(255, 0.7))
        vector.sight(painter, spot(now), 6)
        texts.append((spot(now), 18, 22, '%s %.0f\u00b0' % (
            'BEANS' if self._probe else 'ROASTER', now[1]),
            BEANS if self._probe else ROASTER))

    def _draw_grid(self, painter, project, texts):
        painter.setPen(vector.pen(55))
        step = next(s for s in (1, 2, 5, 10, 100) if self.minutes / s <= 8)
        marks = [m * step for m in range(int(self.minutes / step) + 1)]
        for minute in marks:
            x = 2.0 * minute / self.minutes - 1
            painter.drawLine(project(x, 0, -WIDE), project(x, 0, WIDE))
            texts.append((project(x, 0, WIDE + 0.12), -10, 4, '%d:00' % minute, 140))
        every = next(s for s in (10, 20, 50, 100, 1000)
                     if self.fastest / s <= 4)
        for rate in range(0, int(self.fastest) + 1, every):
            z = 2 * WIDE * rate / self.fastest - WIDE
            painter.drawLine(project(-1, 0, z), project(1, 0, z))
            texts.append((project(1.06, 0, z), 0, 4, '%+d/MIN' % rate, 140))

        # Temperatures on a post at the corner that is farthest to the left.
        x, z = min(((x, z) for x in (-1, 1) for z in (-WIDE, WIDE)),
                   key=lambda c: project(c[0], 0, c[1]).x())
        painter.setPen(vector.pen(90))
        painter.drawLine(project(x, 0, z), project(x, 1.05, z))
        for temp in range(int(self.low) + 50, int(self.high) + 1, 50):
            at = project(x, 1.05 * (temp - self.low) / (self.high - self.low), z)
            painter.drawLine(at, at + QtCore.QPointF(3, 0))
            texts.append((at, 9, 4, '%d\u00b0' % temp, 140))
