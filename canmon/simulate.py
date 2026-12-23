"""Make a realistic ride as CAN frames, with an optional fault injected."""
from __future__ import annotations

import math
import random
from typing import Iterator

import can
import cantools

from .monitor import DBC

FAULTS = ("cell_overtemp", "cell_undervoltage", "cell_imbalance", "isolation_low",
          "bus_voltage_mismatch", "throttle_with_brake", "lost_InverterStatus")


def ride(seconds: float = 20, fault: str | None = None, at: float = 10, seed: int = 1,
         glitch_rate: float = 0.0) -> Iterator[can.Message]:
    """Yield frames in time order. `glitch_rate` adds single-frame spikes that must not raise a fault."""
    if fault is not None and fault not in FAULTS:
        raise ValueError(f"unknown fault {fault!r}")
    rng = random.Random(seed)
    db = cantools.database.load_file(DBC)
    periods = [(m, m.cycle_time) for m in db.messages]
    soc, temp = 95.0, 28.0
    for ms in range(int(seconds * 1000)):
        due = [m for m, period in periods if ms % period == 0]
        if not due:
            continue
        t = ms / 1000
        on = lambda name, broken=t >= at: fault == name and broken  # noqa: E731
        throttle = max(0.0, 55 + 45 * math.sin(t / 2.5))
        current = 3.2 * throttle
        soc = max(0.0, soc - current * 1e-6)
        temp += current * 2e-6
        volts = 500 + soc * 0.9 - current * 0.06
        cell = volts / 141
        values = {
            "PackVoltage": volts, "PackCurrent": current, "StateOfCharge": round(soc * 2) / 2,
            "IsolationKohm": 120 if on("isolation_low") else 2000 + rng.randint(-50, 50),
            "CellMin": 2.6 if on("cell_undervoltage") else cell - (0.25 if on("cell_imbalance") else 0.01),
            "CellMax": 2.65 if on("cell_undervoltage") else cell + 0.01, "TempMax": 66 if on("cell_overtemp") else round(temp),
            "BusVoltage": volts - (60 if on("bus_voltage_mismatch") else rng.uniform(0, 2)),
            "MotorRpm": round(throttle * 60), "Torque": throttle * 4.5, "InverterTemp": 45,
            "Throttle": 60 if on("throttle_with_brake") else throttle, "Speed": throttle * 2,
            "Brake": 1 if on("throttle_with_brake") else 0,
        }
        for message in due:
            if message.name == "InverterStatus" and on("lost_InverterStatus"):
                continue
            data = {s.name: values[s.name] for s in message.signals}
            if message.name == "PackStatus" and rng.random() < glitch_rate:
                data["IsolationKohm"] = 0
            yield can.Message(timestamp=t, arbitration_id=message.frame_id,
                              data=message.encode(data), is_extended_id=False)
