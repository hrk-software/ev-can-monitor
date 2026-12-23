"""Decode CAN frames and raise faults that hold up on a noisy bus."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Iterable, Iterator

import can
import cantools

from .rules import Rule, load_rules

DBC = Path(__file__).with_name("ev_bike.dbc")


@dataclass(frozen=True)
class Event:
    time: float
    fault: str
    severity: str
    active: bool
    detail: str = ""


def load_database(path=DBC) -> cantools.database.Database:
    # Real DBC files often break small rules of the format. Decode what we can.
    return cantools.database.load_file(path, strict=False)


def periods(frames: Iterable[can.Message]) -> dict[int, float]:
    """Learn how often each message arrives from a healthy log, in milliseconds."""
    times: dict[int, list[float]] = {}
    for f in frames:
        times.setdefault(f.arbitration_id, []).append(f.timestamp)
    return {i: median(b - a for a, b in zip(t, t[1:])) * 1000 for i, t in times.items() if len(t) >= 10}


@dataclass
class Monitor:
    db: cantools.database.Database = field(default_factory=load_database)
    rules: tuple[Rule, ...] | None = None  # None: the example rules
    cycles: dict[int, float] | None = None  # message periods in ms; None: use the DBC's
    stale_cycles: int = 5  # a message is lost after this many missed periods
    signals: dict = field(default_factory=dict)
    active: set = field(default_factory=set)
    frames: int = 0
    unknown: int = 0

    def __post_init__(self):
        if self.rules is None:
            self.rules = load_rules(DBC.with_suffix(".toml"), self.db)
        self._messages = {m.frame_id: m for m in self.db.messages}
        if self.cycles is None:
            self.cycles = {m.frame_id: m.cycle_time for m in self.db.messages if m.cycle_time}
        self._seen: dict[int, float] = {}
        self._since: dict[str, float] = {}
        self._start: float | None = None

    def feed(self, frame: can.Message) -> list[Event]:
        """Take one frame in and return the faults that changed."""
        now = frame.timestamp
        if self._start is None:
            self._start = now
        self.frames += 1
        message = self._messages.get(frame.arbitration_id)
        if message is None or frame.is_error_frame or frame.is_remote_frame:
            self.unknown += 1
            return self._stale(now)
        try:
            decoded = message.decode(bytes(frame.data), decode_choices=False, allow_truncated=False)
            if not isinstance(decoded, dict):
                return self._stale(now)  # a container message; not supported
        except (cantools.database.Error, ValueError):
            self.unknown += 1  # short or damaged frame: treat it as not received
            return self._stale(now)
        self._seen[message.frame_id] = now
        self.signals.update(decoded)
        return self._stale(now) + self._check(now)

    def run(self, frames: Iterable[can.Message]) -> Iterator[Event]:
        for frame in frames:
            yield from self.feed(frame)

    def _set(self, now, name, severity, on, detail="") -> list[Event]:
        if on == (name in self.active):
            return []
        (self.active.add if on else self.active.discard)(name)
        return [Event(now, name, severity, on, detail)]

    def _check(self, now: float) -> list[Event]:
        events = []
        for rule in self.rules:
            if any(n not in self.signals for n in rule.needs):
                continue
            if not _holds(rule, self.signals):
                self._since.pop(rule.name, None)
                events += self._set(now, rule.name, rule.severity, False)
                continue
            since = self._since.setdefault(rule.name, now)
            if now - since >= rule.hold:
                detail = ", ".join(f"{n}={self.signals[n]:g}" for n in rule.needs)
                events += self._set(now, rule.name, rule.severity, True, detail)
        return events

    def _stale(self, now: float) -> list[Event]:
        events = []
        for frame_id, cycle in self.cycles.items():
            message = self._messages.get(frame_id)
            if message is None:
                continue
            gap = now - self._seen.get(frame_id, self._start)
            lost = gap > self.stale_cycles * cycle / 1000
            events += self._set(now, f"lost_{message.name}", "stop", lost, f"silent for {gap * 1000:.0f} ms" if lost else "")
        return events


def _holds(rule: Rule, signals: dict) -> bool:
    try:
        return bool(rule.test(signals))
    except ZeroDivisionError:
        return False
