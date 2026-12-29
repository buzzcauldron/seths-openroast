# -*- coding: utf-8 -*-
"""FreshRoast SR900 driver (Bluetooth Low Energy).

The wire protocol (frame layout, command token, message ids, and the notes on
how the firmware behaves) is derived from artisanlib/sr900.py of the Artisan
roaster scope, https://github.com/artisan-roaster-scope/artisan
Copyright (C) 2010-2026 The Artisan team represented by
  Marko Luther <marko.luther@gmx.net> (maintainer) and all contributors

Modified for Openroast in December 2026: rewritten around a single asyncio
loop, given the interface of the freshroastsr700 package, and extended with
closed-loop temperature control and recovery from lost connections.

This file is free software: you can redistribute it and/or modify it under the
terms of the GNU Affero General Public License as published by the Free
Software Foundation, either version 3 of the License, or (at your option) any
later version. It is distributed WITHOUT ANY WARRANTY; see
static/License/LICENSE.AGPL.
"""
import asyncio
import atexit
import logging
import os
import random
import threading
import time
from collections import deque

log = logging.getLogger(__name__)

# -- wire protocol -----------------------------------------------------------

SERVICE_UUID = '0000df00-0000-1000-8000-00805f9b34fb'
NOTIFY_UUID = '0000df01-0000-1000-8000-00805f9b34fb'
WRITE_UUID = '0000df02-0000-1000-8000-00805f9b34fb'
DEVICE_NAME = 'SR900'

FRAME_LEN = 34
STX = 0x20
RESERVED = b'SEQO'
ETX = b'\x30\x03'
CHECKSUM_POS = 31

# requests: (byte 5, byte 6)
HEAT_SET = (0, 1)
FAN_SET = (0, 2)
START_ROAST = (0, 21)
COOL_DN = (0, 24)
STOP_ROAST = (0, 25)
MAC_REQUEST = (0, 38)
SETTINGS = 43

# responses: byte 6
RES_SETTINGS_ACK = 28
RES_STATUS = 33
RES_STARTED = 34
RES_COOLING = 35
RES_FINISHED = 36
RES_MAC = 39

MACHINE_IDLE = 0
MACHINE_ROASTING = 1

# The longest roast the firmware accepts. It ignores a longer one silently.
MAX_ROAST_MINUTES = 15
COOL_MINUTES = 4
# What the roaster's own cooling cycle uses; more air can lift the roasted
# beans out of the chamber.
COOL_FAN = 3
MAX_HEAT = 9


def new_frame(type_ids, payload=b''):
    """Build a request: ids, then payload from byte 7, then random padding."""
    b = bytearray(FRAME_LEN)
    b[0] = STX
    b[1:5] = RESERVED
    b[5], b[6] = type_ids
    b[7:7 + len(payload)] = payload
    for i in range(7 + len(payload), CHECKSUM_POS):
        b[i] = random.randint(0, 255)
    b[32:34] = ETX
    return finalize(b)


def finalize(b):
    b[CHECKSUM_POS] = sum(b[1:CHECKSUM_POS]) & 0xFF
    return b


def valid_frame(d):
    return (len(d) == FRAME_LEN and d[0] == STX and bytes(d[32:34]) == ETX
            and sum(d[1:CHECKSUM_POS]) & 0xFF == d[CHECKSUM_POS])


def command_token(mac, rnd):
    """Token carried in bytes 1..4 of every request except MAC_REQUEST."""
    bump = (0, 2, 4, 8, 16, 32, 64, 128)
    return bytes(((m + 1 if m in bump else m) * r) & 0xFF
                 for m, r in zip((mac[5], mac[4], mac[3], mac[2]), rnd))


def settings_byte(high_altitude=False, voltage=1):
    """64 selects the bean probe; voltage 0: <113V, 1: 113-118V, 2: >118V."""
    return 64 + (8 if high_altitude else 0) + (1, 2, 4)[voltage]


def be16(d, i):
    return d[i] * 256 + d[i + 1]


class BleakLink(object):
    """The real Bluetooth connection."""

    async def open(self, on_notify, on_found):
        # Imported here so other roasters do not need Bluetooth support.
        from bleak import BleakClient, BleakScanner

        def match(device, adv):
            name = adv.local_name or device.name
            if name:
                return name.upper().startswith(DEVICE_NAME)
            return SERVICE_UUID in [u.lower() for u in adv.service_uuids]

        device = await BleakScanner.find_device_by_filter(match, timeout=10)
        if device is None:
            return False
        on_found()
        self._client = BleakClient(device, timeout=10)
        await self._client.connect()
        await self._client.start_notify(
            NOTIFY_UUID, lambda _char, data: on_notify(bytes(data)))
        return True

    @property
    def is_open(self):
        client = getattr(self, '_client', None)
        return client is not None and client.is_connected

    async def write(self, frame):
        await self._client.write_gatt_char(
            WRITE_UUID, bytes(frame), response=True)

    async def close(self):
        client = getattr(self, '_client', None)
        if client is not None:
            await client.disconnect()


class HeatControl(object):
    """Turns temperatures into heat levels, one update every INTERVAL seconds.

    The gains were chosen in simulation, as a balance between overshoot and
    time to target over roasters that react quickly, slowly, strongly, weakly
    or with a delay. They have not been tuned on a real roaster.
    """
    INTERVAL = 2
    KP = 0.03           # heat levels per degree
    KI = 0.0012         # per degree and update
    KD = 0.5            # per degree/second

    def __init__(self):
        self._integral = 0.0
        self._recent = deque(maxlen=6)

    def update(self, temp, target):
        self._recent.append(temp)
        rate = (temp - self._recent[0]) / (
            self.INTERVAL * max(1, len(self._recent) - 1))
        error = target - temp
        other = self.KP * error - self.KD * rate
        output = other + self._integral
        # Do not wind up while the heater is already at its limit.
        if not (output > MAX_HEAT and error > 0 or output < 0 and error < 0):
            self._integral += self.KI * error
            self._integral = min(MAX_HEAT, max(0, self._integral))
        return int(round(min(MAX_HEAT, max(0, other + self._integral))))


class ProbeCheck(object):
    """Notices a bean probe that does not follow the heat.

    A probe that is unplugged, stuck or outside the beans reads too low, and
    the control would answer with full heat until the beans catch fire.
    """
    WINDOW = 30         # seconds
    MOVEMENT = 5        # deg F it has to change in that time ...
    GAP = 150           # ... when the air is this much hotter
    INVALID = 10        # seconds without a usable reading

    def __init__(self):
        self._readings = deque()
        self._valid_at = None

    def failed(self, now, bean, air, valid):
        if valid or self._valid_at is None:
            self._valid_at = now
        if now - self._valid_at > self.INVALID:
            return True
        self._readings.append((now, bean))
        while now - self._readings[0][0] > self.WINDOW + 1:
            self._readings.popleft()
        temps = [t for _, t in self._readings]
        return (now - self._readings[0][0] >= self.WINDOW and
                air - bean > self.GAP and
                max(temps) - min(temps) < self.MOVEMENT)


class LinkError(Exception):
    """The connection is unusable and has to be rebuilt."""


class SR900(object):
    """SR900 with the same interface as freshroastsr700.freshroastsr700.

    All Bluetooth work, temperature control and timekeeping run on one asyncio
    loop in a background thread. Methods and properties called by the user
    interface only record what is wanted; the loop carries it out.
    """
    CS_NOT_CONNECTED = -2
    CS_ATTEMPTING_CONNECT = -1
    CS_CONNECTING = 0
    CS_CONNECTED = 1

    # Heat is cut when a sensor reads outside this range (deg F).
    SENSOR_MIN = 20
    SENSOR_MAX = 575
    MANUAL_LIMIT = 480      # of the beans; heat set by hand is off from here
    STATUS_TIMEOUT = 8
    STOP_RETRY = COOL_MINUTES * 60 + 30

    def __init__(self, link_factory=BleakLink, time_scale=1.0):
        self._link_factory = link_factory
        self._scale = time_scale        # < 1 speeds everything up, for tests
        self._transition = None
        self._thread = None
        self._cont = True
        self._bluetooth_error = None

        # what the user asked for
        self._state = 'idle'
        self._fan_speed = 1
        self._target_temp = 150
        self.manual_level = None        # heat 0 to 8 by hand
        self._time_remaining = 0
        self._total_time = 0

        self._in_control = False        # a roast started here is under way
        self._timed = False             # the section timer may act
        self._roast_started_at = None
        self._stop_sent_at = None       # a stop is outstanding
        self._todo = None               # 'roast', 'cool' or 'idle' to send
        self._todo_since = 0

        self._connected = False
        self._connect_state = self.CS_NOT_CONNECTED
        self._heat_control = HeatControl()
        self._heat_at = None
        self._probe_check = ProbeCheck()
        self.fault = None               # text for the user
        self._heat = 0
        self._current_temp = 150
        self._reset_link_data()

        env = os.environ.get
        self._high_altitude = env('OPENROAST_SR900_HIGH_ALTITUDE', '0') == '1'
        voltage = env('OPENROAST_SR900_VOLTAGE', '1')
        self._voltage = int(voltage) if voltage in ('0', '1', '2') else 1

    def _reset_link_data(self):
        self._link = None
        self._mac = None
        self._rnd = None
        self._token = None
        self._settings_acked = False
        self._machine_state = None
        self._machine_cooling = False
        self._machine_elapsed = 0
        self._bean_temp = None
        self._air_temp = None
        self._fan_reported = None
        self._heat_reported = None
        self._status_at = None
        self._sent = {}                 # HEAT_SET/FAN_SET -> (level, time)

    # -- interface shared with freshroastsr700 --------------------------------

    @property
    def fan_speed(self):
        return self._fan_speed

    @fan_speed.setter
    def fan_speed(self, value):
        if value not in range(1, 10):
            raise ValueError('fan speed must be 1 to 9')
        self._fan_speed = value

    @property
    def target_temp(self):
        return self._target_temp

    @target_temp.setter
    def target_temp(self, value):
        if value not in range(150, 551):
            raise ValueError('target temperature must be 150 to 550')
        self._target_temp = value

    @property
    def current_temp(self):
        return self._current_temp

    @property
    def air_temp(self):
        return self._air_temp

    @property
    def heater_level(self):
        return self._heat

    @property
    def time_remaining(self):
        return self._time_remaining

    @time_remaining.setter
    def time_remaining(self, value):
        self._time_remaining = value

    @property
    def total_time(self):
        return self._total_time

    @total_time.setter
    def total_time(self, value):
        self._total_time = value

    @property
    def connected(self):
        return self._connected

    @property
    def connect_state(self):
        return self._connect_state

    @property
    def connect_message(self):
        """Text for the user while there is no connection."""
        if self._in_control or self._todo in ('cool', 'idle'):
            return ('Lost the connection to your SR900 during a roast.\n'
                    'It may still be heating. Use the controls on the '
                    'roaster.\n\nReconnecting...')
        if self._bluetooth_error:
            return ('Bluetooth is not available. Check that it is on, and '
                    'that Openroast\n(or the terminal you started it from) '
                    'is allowed to use it.')
        if self._connect_state == self.CS_CONNECTING:
            return 'Found your SR900, connecting...'
        return 'Please turn on your SR900.'

    def get_roaster_state(self):
        return self._state

    def set_state_transition_func(self, func):
        if self._thread is not None:
            return False
        self._transition = func
        return True

    def auto_connect(self):
        if self._thread is None:
            self._connect_state = self.CS_ATTEMPTING_CONNECT
            self._thread = threading.Thread(
                name='sr900', target=lambda: asyncio.run(self._main()),
                daemon=True)
            self._thread.start()
            atexit.register(self.disconnect)

    def disconnect(self):
        """Close the connection. A roast under way is put into cooling first,
        because the roaster would otherwise carry on heating by itself."""
        self._cont = False
        if self._thread is not None:
            self._thread.join(timeout=5)

    def roast(self):
        # Recipes call this for every section; only the first one starts.
        if self._state == 'roasting' and self._in_control:
            return
        if not self._connected:
            log.warning('SR900 not connected, roast not started')
            return
        self._heat_control = HeatControl()
        self._heat_at = None
        self._probe_check = ProbeCheck()
        self.fault = None
        self._stop_sent_at = None
        self._in_control = True
        self._timed = True
        self._roast_started_at = None
        self._state = 'roasting'
        self._request('roast')

    def cool(self):
        self._in_control = False
        self._timed = True
        self._stop_sent_at = None
        self._state = 'cooling'
        self._request('cool')

    def idle(self):
        self._in_control = False
        self._timed = False
        # The roaster refuses to stop while hot, and each refusal restarts its
        # cooling cycle. So never repeat a stop that is already outstanding.
        if self._stop_sent_at is not None or self._state == 'idle':
            return
        self._state = 'idle'
        self._request('idle')

    def _request(self, what):
        self._todo_since = self._now()
        self._todo = what

    # -- background loop ------------------------------------------------------

    def _now(self):
        return time.monotonic() / self._scale

    async def _sleep(self, seconds):
        await asyncio.sleep(seconds * self._scale)

    async def _main(self):
        clock = asyncio.ensure_future(self._clock())
        while self._cont:
            try:
                await self._session()
            except LinkError as e:
                log.error('SR900: %s, reconnecting', e)
            except Exception as e:  # Bluetooth backends raise many types
                self._bluetooth_error = str(e) or type(e).__name__
                log.error('SR900 connection failed: %r', e)
            self._connected = False
            self._connect_state = self.CS_ATTEMPTING_CONNECT
            link = self._link
            self._reset_link_data()
            if link is not None:
                try:
                    await asyncio.wait_for(link.close(), 3)
                except Exception as e:
                    log.debug('closing the link: %r', e)
            if self._cont:
                await self._sleep(1)
        clock.cancel()
        self._connect_state = self.CS_NOT_CONNECTED

    async def _session(self):
        """Connect, hand-shake, then run until the link fails or we quit."""
        link = self._link = self._link_factory()

        def found():
            self._connect_state = self.CS_CONNECTING

        opening = asyncio.ensure_future(link.open(self._on_notify, found))
        give_up = self._now() + 20
        while not opening.done():
            if not self._cont:
                opening.cancel()
                return
            if (self._connect_state != self.CS_CONNECTING and
                    self._now() > give_up):
                # A scan takes 10 seconds. macOS never starts it while the
                # permission to use Bluetooth is undecided.
                opening.cancel()
                raise RuntimeError('Bluetooth does not respond')
            await asyncio.wait([opening], timeout=0.2 * self._scale)
        found_it = opening.result()
        self._bluetooth_error = None
        if not found_it:
            return
        await self._handshake()
        await self._adopt_machine_state()
        self._connected = True
        self._connect_state = self.CS_CONNECTED
        while self._cont:
            self._check_link()
            await self._step()
            await self._sleep(0.25)
        if self._in_control or self._todo in ('cool', 'idle'):
            await self._send_cool()

    async def _wait_for(self, condition, seconds):
        end = self._now() + seconds
        while self._cont and self._link.is_open and self._now() < end:
            if condition():
                return True
            await self._sleep(0.1)
        return bool(condition())

    async def _handshake(self):
        # The roaster is known to drop the first request, so try a few times.
        # Wait well beyond the usual one second: the answer does not say which
        # request it belongs to, and pairing it wrongly gives a bad token.
        for _ in range(3):
            frame = new_frame(MAC_REQUEST)
            self._rnd = bytes(frame[7:11])
            await self._link.write(frame)
            if await self._wait_for(lambda: self._token, 4):
                break
        else:
            raise LinkError('no answer to the handshake')

        frame = new_frame((settings_byte(self._high_altitude, self._voltage),
                           SETTINGS), self._mac)
        await self._send(frame)
        # Commands sent before this is acknowledged can be lost.
        await self._wait_for(lambda: self._settings_acked, 8)
        if not await self._wait_for(lambda: self._status_at is not None, 8):
            raise LinkError('no status received')

        # A bad token makes the roaster ignore every command without an error.
        # Prove it works by setting the fan level and watching it come back.
        if self._machine_state == MACHINE_IDLE or self._in_control:
            level = self._fan_speed
        else:
            level = self._fan_reported
        await self._set_level(FAN_SET, level)
        if not await self._wait_for(lambda: self._fan_reported == level, 6):
            raise LinkError('commands are not accepted')

    async def _adopt_machine_state(self):
        """Line our state up with whatever the roaster is doing."""
        running = self._machine_state != MACHINE_IDLE
        if self._todo in ('cool', 'idle'):
            if not running:
                self._todo = None
                self._finished()
            self._stop_sent_at = None
            return              # still to be delivered, _step() sends it
        self._todo = None       # never start a roast because of a reconnect
        if self._in_control:
            if not running:
                self._finished()
            elif (self._machine_cooling or
                  (self._heat > 0 and self._heat_reported == 0) or
                  (self._roast_started_at is not None and
                   self._machine_elapsed + 15 <
                   self._now() - self._roast_started_at)):
                # It went into cooling meanwhile: the heat is off, or its
                # clock, which restarts when cooling begins, is behind ours.
                self._cooling_by_itself()
                await self._set_level(FAN_SET, COOL_FAN)
        elif running:
            if self._state == 'idle':
                self._state = 'cooling' if self._machine_cooling else 'roasting'
        else:
            self._finished()

    def _check_link(self):
        if not self._link.is_open:
            raise LinkError('connection lost')
        if self._now() - self._status_at > self.STATUS_TIMEOUT:
            raise LinkError('no status received')

    async def _step(self):
        todo = self._todo
        if todo is not None:
            self._todo = None
            try:
                if todo == 'roast':
                    await self._send_start()
                elif todo == 'cool':
                    await self._send_cool()
                else:
                    await self._send_stop()
            except Exception:
                # Deliver it after reconnecting, unless there is a newer one.
                if self._todo is None:
                    self._todo = todo
                raise
            return

        if self._stop_sent_at is not None:
            if self._machine_state == MACHINE_IDLE and not self._machine_cooling:
                self._finished()
            elif self._now() - self._stop_sent_at > self.STOP_RETRY:
                await self._send_stop()
            return

        # A start is ignored without an answer when the roaster dislikes it.
        if (self._state != 'idle' and self._machine_state == MACHINE_IDLE and
                self._now() - self._todo_since > 6):
            log.warning('SR900 is idle although %s was requested', self._state)
            self._finished()

        if self._in_control and self._machine_state == MACHINE_ROASTING:
            if self._roast_started_at is None:
                self._roast_started_at = self._now()
            await self._control()
        elif self._state == 'idle' and self._machine_state == MACHINE_IDLE:
            await self._set_level(FAN_SET, self._fan_speed)

    async def _control(self):
        await self._set_level(FAN_SET, self._fan_speed)
        now = self._now()
        bean, air = self._bean_temp, self._air_temp
        if not self._in_control:
            return
        if self._probe_check.failed(now, bean, air, self._plausible(bean, air)):
            self.fault = (
                'Roast stopped: the bean probe does not follow the heat.\n\n'
                'The roaster is cooling. Check that the probe is plugged in '
                'and sits in the beans.')
            log.error('SR900 probe fault, beans %s, air %s', bean, air)
            self._cooling_by_itself()
            self._request('cool')
            return
        if self._heat_at is None or now - self._heat_at >= HeatControl.INTERVAL:
            self._heat_at = now
            self._heat = self._heat_for(bean, air)
        # The user may have pressed COOL or STOP while the fan was being set.
        if self._in_control:
            await self._set_level(HEAT_SET, self._heat)

    def _plausible(self, bean, air):
        # Hot air alone is no fault, _heat_for() deals with it.
        return (self.SENSOR_MIN <= bean <= self.SENSOR_MAX and
                self.SENSOR_MIN <= air)

    def _heat_for(self, bean, air):
        if not self._plausible(bean, air) or air > self.SENSOR_MAX:
            log.warning('SR900 heat cut, sensors read %s and %s', bean, air)
            return 0
        automatic = self._heat_control.update(bean, self._target_temp)
        manual = self.manual_level
        if manual is None:
            return automatic
        return manual if bean < self.MANUAL_LIMIT else 0

    # -- sending --------------------------------------------------------------

    async def _send(self, frame):
        frame[1:5] = self._token
        await asyncio.wait_for(self._link.write(finalize(frame)), 5)

    async def _set_level(self, kind, level):
        """Send a heat or fan level if it changed or did not take effect."""
        sent, at = self._sent.get(kind, (None, 0))
        reported = self._heat_reported if kind == HEAT_SET else self._fan_reported
        if level == sent and (level == reported or self._now() - at < 4):
            return
        self._sent[kind] = (level, self._now())
        # Byte 14 has to be 0 for heat; it is padding for fan.
        extra = b'\x00' if kind == HEAT_SET else b''
        await self._send(new_frame(kind, self._mac + bytes([level]) + extra))

    async def _send_start(self):
        self._sent.clear()
        # The firmware's own timer is the backstop if we lose the connection.
        # A heat or fan level of 0 makes it ignore the start.
        await self._send(new_frame(START_ROAST, self._mac + bytes(
            [MAX_ROAST_MINUTES, COOL_MINUTES, 1, self._fan_speed, 0, 0])))

    async def _send_cool(self):
        self._heat = 0
        self._sent.clear()
        await self._send(new_frame(COOL_DN, self._mac))
        await self._set_level(HEAT_SET, 0)
        await self._set_level(FAN_SET, COOL_FAN)

    async def _send_stop(self):
        self._heat = 0
        self._sent.clear()
        self._stop_sent_at = self._now()
        await self._set_level(HEAT_SET, 0)
        await self._send(new_frame(STOP_ROAST, self._mac))

    # -- receiving ------------------------------------------------------------

    def _on_notify(self, d):
        if not valid_frame(d):
            log.debug('SR900 invalid frame ignored: %s', d.hex())
            return
        kind = d[6]
        if kind == RES_MAC:
            if self._rnd is not None:
                self._mac = bytes(d[7:13])
                self._token = command_token(self._mac, self._rnd)
        elif kind == RES_SETTINGS_ACK:
            self._settings_acked = True
        elif kind == RES_STATUS:
            self._fan_reported = d[13]
            self._heat_reported = d[14]
            self._bean_temp = be16(d, 17)
            self._air_temp = be16(d, 19)
            if self.SENSOR_MIN <= self._bean_temp <= self.SENSOR_MAX:
                self._current_temp = self._bean_temp
            self._machine_state = d[21]
            self._machine_elapsed = d[22] * 60 + d[23]
            if self._machine_state == MACHINE_IDLE:
                self._machine_cooling = False
            self._status_at = self._now()
        elif kind == RES_STARTED:
            self._machine_state = MACHINE_ROASTING
            self._machine_cooling = False
            if not self._in_control and self._todo is None:
                self._state = 'roasting'        # started at the roaster
        elif kind == RES_COOLING:
            # The status keeps saying "roasting" while the roaster cools.
            self._machine_cooling = True
            if self._in_control and self._todo is None:
                self._cooling_by_itself()
            elif self._todo is None:
                self._state = 'cooling'
        elif kind == RES_FINISHED:
            self._machine_state = MACHINE_IDLE
            self._machine_cooling = False
            if self._todo is None:
                self._finished()

    def _cooling_by_itself(self):
        """The roaster ended our roast: its timer ran out or someone used its
        buttons. The rest of the recipe must not start the heat again."""
        self._in_control = False
        self._timed = False
        self._heat = 0
        self._time_remaining = 0
        self._state = 'cooling'

    def _finished(self):
        self._in_control = False
        self._timed = False
        self._stop_sent_at = None
        self._roast_started_at = None
        self._heat = 0
        self._state = 'idle'

    # -- timekeeping ----------------------------------------------------------

    async def _clock(self):
        """Count seconds and move the recipe on, connected or not."""
        due = self._now() + 1
        while True:
            await self._sleep(max(0, due - self._now()))
            due += 1
            if self._state not in ('roasting', 'cooling'):
                continue
            self._total_time += 1
            if self._time_remaining > 0:
                self._time_remaining -= 1
                continue
            # Leave alone what was started or ended at the roaster.
            if self._timed and self._todo is None:
                try:
                    (self._transition or self.idle)()
                except Exception:
                    log.exception('moving to the next section failed')
                    self.cool()
