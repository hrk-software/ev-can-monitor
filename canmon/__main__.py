"""canmon: find faults in CAN bus data from any vehicle with a DBC file."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import can

from .monitor import DBC, Monitor, load_database, periods
from .report import build
from .rules import RuleError, load_rules
from .simulate import FAULTS, ride


class Problem(Exception):
    pass


def _read(path: str):
    if not Path(path).is_file():
        raise Problem(f"no such log: {path}")
    try:
        with can.LogReader(path) as reader:
            yield from reader
    except (ValueError, KeyError, IndexError, EOFError, can.CanError) as error:
        raise Problem(f"{path} can't be read as a CAN log: {error}") from None


def _monitor(args) -> Monitor:
    try:
        db = load_database(args.dbc)
    except Exception as error:  # cantools raises many kinds for a broken file
        raise Problem(f"{args.dbc} can't be read: {error}") from None
    if args.dbc != str(DBC) and not args.rules:
        raise Problem("add --rules with a rules file for your DBC file")
    cycles = periods(_read(args.healthy)) if getattr(args, "healthy", None) else None
    return Monitor(db, load_rules(args.rules or DBC.with_suffix(".toml"), db), cycles)


def _show(event, start) -> None:
    state = event.severity.upper() if event.active else "clear"
    print(f"{event.time - start:8.3f}s  {state:5}  {event.fault}  {event.detail}".rstrip(), flush=True)


def _finish(monitor: Monitor, stops: int) -> int:
    print(f"{monitor.frames} frames, {monitor.unknown} not decoded, active faults: {', '.join(sorted(monitor.active)) or 'none'}")
    return 1 if stops else 0


def _watch(monitor: Monitor, frames) -> int:
    stops, start = 0, None
    for frame in frames:
        start = frame.timestamp if start is None else start
        for event in monitor.feed(frame):
            stops += event.active and event.severity == "stop"
            _show(event, start)
    return _finish(monitor, stops)


def run(args) -> int:
    if args.command == "simulate":
        count = 0
        with can.Logger(args.log) as log:
            for frame in ride(args.seconds, args.fault, at=args.seconds / 2, glitch_rate=args.glitches):
                log.on_message_received(frame)
                count += 1
        print(f"wrote {count} frames to {args.log}")
        return 0
    if args.command == "signals":
        for message in load_database(args.dbc).messages:
            print(f"{message.name} (0x{message.frame_id:X})")
            for s in message.signals:
                print(f"  {s.name}{f' [{s.unit}]' if s.unit else ''}")
        return 0
    monitor = _monitor(args)
    if args.command == "check":
        return _watch(monitor, _read(args.log))
    if args.command == "report":
        page, events = build(_read(args.log), monitor, f"CAN report: {Path(args.log).name}")
        Path(args.out).write_text(page, encoding="utf-8")
        print(f"wrote {args.out}")
        return _finish(monitor, sum(e.active and e.severity == "stop" for e in events))
    try:
        bus = can.Bus(interface=args.interface, channel=args.channel, bitrate=args.bitrate)
    except (can.CanError, OSError, ValueError, ImportError) as error:
        raise Problem(f"can't open the CAN bus: {error}") from None

    def frames():
        while (frame := bus.recv(args.idle)) is not None:
            yield frame
        print("the bus went quiet")
    with bus:
        try:
            return _watch(monitor, frames())
        except KeyboardInterrupt:
            return _finish(monitor, 0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="canmon", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sim = commands.add_parser("simulate", help="write a simulated ride to a CAN log")
    sim.add_argument("log")
    sim.add_argument("--fault", choices=FAULTS)
    sim.add_argument("--seconds", type=float, default=20)
    sim.add_argument("--glitches", type=float, default=0.0, help="share of pack frames with a one-frame spike")
    signals = commands.add_parser("signals", help="list the signals in a DBC file, to write rules with")
    signals.add_argument("dbc")
    for name, words in (("check", "print the faults in a CAN log"), ("report", "turn a CAN log into an HTML page"), ("live", "watch a real CAN bus")):
        sub = commands.add_parser(name, help=words)
        if name != "live":
            sub.add_argument("log", help=".log, .asc, .blf, .trc or .csv")
        sub.add_argument("--dbc", default=str(DBC), help="your vehicle's DBC file")
        sub.add_argument("--rules", help="your rules file")
        sub.add_argument("--healthy", help="a good log to learn message timing from, if the DBC has none")
        if name == "report":
            sub.add_argument("--out", default="report.html")
        if name == "live":
            sub.add_argument("--interface", default="socketcan")
            sub.add_argument("--channel", default="can0")
            sub.add_argument("--bitrate", type=int, default=500_000)
            sub.add_argument("--idle", type=float, default=10, help="stop after this many silent seconds")
    try:
        return run(parser.parse_args(argv))
    except (Problem, RuleError) as error:
        print(f"canmon: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
