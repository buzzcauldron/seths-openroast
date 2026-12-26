# -*- coding: utf-8 -*-
"""Simulated SR900, for trying Openroast without a roaster and for tests.

It speaks the real wire protocol and imitates the firmware behaviour described
in Artisan's SR900 driver, including its silent refusals. Derived from the
same source as sr900.py and under the same license (AGPL v3 or later).
"""
import asyncio
import time

from openroast import sr900 as p


class Machine(object):
    """The roaster itself; it lives on while connections come and go."""
    MAC = bytes((0xA1, 0xB2, 0xC3, 0xD5, 0x40, 0xF9))

    def __init__(self, time_scale=1.0):
        self.scale = time_scale
        self.state = p.MACHINE_IDLE
        self.cooling = False
        self.heat = 1
        self.fan = 1
        self.bean = 75.0
        self.air = 75.0
        self.started = 0
        self.limit = 0
        self.cool_limit = 0
        self.updated = self.now()
        self.log = []               # names of the commands it accepted
        self.max_heat = 0
        # faults for tests
        self.reachable = True
        self.bean_fault = None
        self.ignore_first_mac = True
        self.link = None

    def now(self):
        return time.monotonic() / self.scale

    def advance(self):
        now = self.now()
        dt, self.updated = min(now - self.updated, 5), now
        running = self.state == p.MACHINE_ROASTING
        heat = self.heat if running and not self.cooling else 0
        self.max_heat = max(self.max_heat, heat)
        self.air += (75 + heat * 60 - self.air) * min(1, dt / 12)
        self.bean += (self.air - self.bean) * min(1, dt / 25)
        if running and now - self.started >= (
                self.cool_limit if self.cooling else self.limit):
            if self.cooling:
                self.finish()
            else:
                self.cool()

    def emit(self, kind, body=b''):
        if self.link is not None:
            self.link.notify(bytes(p.new_frame((0, kind), body)))

    def cool(self):
        self.state = p.MACHINE_ROASTING
        self.cooling = True
        self.heat, self.fan = 0, p.COOL_FAN
        self.started = self.now()
        self.emit(p.RES_COOLING)

    def finish(self):
        self.state = p.MACHINE_IDLE
        self.cooling = False
        self.emit(p.RES_FINISHED)

    def status(self):
        self.advance()
        bean = int(self.bean if self.bean_fault is None else self.bean_fault)
        elapsed = 0
        if self.state == p.MACHINE_ROASTING:
            elapsed = int(self.now() - self.started)
        self.emit(p.RES_STATUS, self.MAC + bytes((
            self.fan, self.heat, bean >> 8, bean & 255, bean >> 8, bean & 255,
            int(self.air) >> 8, int(self.air) & 255, self.state,
            elapsed // 60, elapsed % 60)))

    def command(self, d):
        kind = (d[5], d[6])
        if kind == p.HEAT_SET:
            self.heat = d[13]
        elif kind == p.FAN_SET:
            self.fan = d[13]
        elif d[6] == p.SETTINGS:
            self.log.append('settings')
            self.emit(p.RES_SETTINGS_ACK)
        elif kind == p.START_ROAST:
            minutes, cool, heat, fan = d[13:17]
            if not (0 < minutes <= p.MAX_ROAST_MINUTES and heat and fan):
                return
            self.log.append('start')
            self.state, self.cooling = p.MACHINE_ROASTING, False
            self.heat, self.fan = heat, fan
            self.limit, self.cool_limit = minutes * 60, cool * 60
            self.started = self.now()
            self.emit(p.RES_STARTED)
        elif kind == p.COOL_DN:
            self.log.append('cool')
            self.cool()
        elif kind == p.STOP_ROAST:
            self.log.append('stop')
            if self.state == p.MACHINE_ROASTING and self.bean > 120:
                self.cool()         # refused while hot
            else:
                self.finish()


class SimLink(object):
    """Stands in for sr900.BleakLink."""

    def __init__(self, machine):
        self.machine = machine
        self.is_open = False
        self.token = None

    async def open(self, on_notify, on_found):
        await asyncio.sleep(1 * self.machine.scale)
        if not self.machine.reachable:
            return False
        on_found()
        self.notify = on_notify
        self.machine.link = self
        self.is_open = True
        self._task = asyncio.ensure_future(self._report())
        return True

    async def _report(self):
        while self.is_open:
            await asyncio.sleep(0.5 * self.machine.scale)
            if not self.machine.reachable:
                await self.close()
            elif self.token:
                self.machine.status()

    async def write(self, frame):
        if not self.is_open:
            raise ConnectionError('not connected')
        if not p.valid_frame(frame):
            return
        if (frame[5], frame[6]) == p.MAC_REQUEST:
            if self.machine.ignore_first_mac:
                self.machine.ignore_first_mac = False
                return
            self.token = p.command_token(self.machine.MAC, frame[7:11])
            self.machine.emit(p.RES_MAC, self.machine.MAC)
        elif bytes(frame[1:5]) == self.token:
            self.machine.advance()
            self.machine.command(frame)

    async def close(self):
        self.is_open = False
        if self.machine.link is self:
            self.machine.link = None


def simulated_sr900():
    machine = Machine()
    return p.SR900(link_factory=lambda: SimLink(machine))
