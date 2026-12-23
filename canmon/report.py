"""One HTML file that shows what went wrong and what the signals did around it."""
from __future__ import annotations

from html import escape
from typing import Iterable

import can

from .monitor import Event, Monitor

STYLE = """:root{color-scheme:light}body{margin:0;background:#f4f1ea;color:#1d2a2f;font:16px/1.5 system-ui,sans-serif}
main{max-width:860px;margin:auto;padding:32px 20px}h1{font-size:26px;margin:0}h2{font-size:18px;margin:0}
section{background:#fffdf8;border:1px solid #d3cdbf;border-radius:12px;padding:18px;margin:18px 0}
.stop{color:#a8321f;font-weight:700}.warn{color:#8a5a00;font-weight:700}.ok{color:#1e6b45;font-weight:700}.dim{color:#5b6a6e}
svg{width:100%;height:auto;display:block;margin-top:10px}p{margin:4px 0}"""
BEFORE, AFTER, WIDTH, HEIGHT = 2.0, 2.0, 820, 130


def _plot(name: str, points: list[tuple[float, float]], start: float, at: float) -> str:
    low, high = min(v for _, v in points), max(v for _, v in points)
    span = (high - low) or 1
    x = lambda t: (t - at + BEFORE) / (BEFORE + AFTER) * WIDTH  # noqa: E731
    y = lambda v: HEIGHT - 12 - (v - low) / span * (HEIGHT - 40)  # noqa: E731
    step = max(1, len(points) // 800)
    line = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in points[::step])
    return (f'<svg viewBox="0 0 {WIDTH} {HEIGHT}" role="img" aria-label="{escape(name)} from {low:g} to {high:g}">'
            f'<line x1="{x(at):.1f}" x2="{x(at):.1f}" y1="20" y2="{HEIGHT}" stroke="#a8321f" stroke-dasharray="4 4"/>'
            f'<polyline fill="none" stroke="#0f5c5c" stroke-width="2" points="{line}"/>'
            f'<text x="0" y="13" font-size="13" fill="#1d2a2f">{escape(name)}: {low:g} to {high:g}</text></svg>')


def build(frames: Iterable[can.Message], monitor: Monitor, title: str, limit: int = 30) -> tuple[str, list[Event]]:
    """Run the frames through the monitor and return the page and every event."""
    needs = {r.name: r.needs for r in monitor.rules}
    wanted = {n for names in needs.values() for n in names}
    history: dict[str, list[tuple[float, float]]] = {n: [] for n in wanted}
    events: list[Event] = []
    first = last = None
    owners = {s.name: m.frame_id for m in monitor.db.messages for s in m.signals if s.name in wanted}
    by_frame: dict[int, list[str]] = {}
    for signal, frame_id in owners.items():
        by_frame.setdefault(frame_id, []).append(signal)
    for frame in frames:
        first = frame.timestamp if first is None else first
        last = frame.timestamp
        events += monitor.feed(frame)
        for name in by_frame.get(frame.arbitration_id, ()):
            if name in monitor.signals:
                history[name].append((frame.timestamp, float(monitor.signals[name])))
    first, last = first or 0, last or 0
    raised = [e for e in events if e.active]
    stops = sum(e.severity == "stop" for e in raised)
    parts = [f"<p>{monitor.frames:,} frames over {last - first:.1f} seconds. "
             + (f'<span class="stop">{stops} stop</span> and <span class="warn">{len(raised) - stops} warning</span> faults.' if raised
                else '<span class="ok">No faults.</span>') + "</p>"]
    for event in raised[:limit]:
        over = next((e.time for e in events if e.fault == event.fault and not e.active and e.time > event.time), None)
        plots = ""
        for name in needs.get(event.fault, ()):
            near = [p for p in history[name] if event.time - BEFORE <= p[0] <= event.time + AFTER]
            if len(near) > 1:
                plots += _plot(name, near, first, event.time)
        parts.append(f'<section><h2><span class="{event.severity}">{event.severity.upper()}</span> {escape(event.fault)}</h2>'
                     f'<p class="dim">At {event.time - first:.3f} s, {"cleared after " + format(over - event.time, ".3f") + " s" if over else "never cleared"}. {escape(event.detail)}</p>{plots}</section>')
    if len(raised) > limit:
        parts.append(f"<p>{len(raised) - limit} more faults are not shown.</p>")
    page = (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(title)}</title><style>{STYLE}</style><main><h1>{escape(title)}</h1>{''.join(parts)}</main></html>")
    return page, events
