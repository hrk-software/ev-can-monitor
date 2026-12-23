# canmon

**Find out what went wrong on a vehicle from its CAN bus data.** Give it a log, a DBC file and a few plain-text rules. It tells you what failed, when, and what the signals were doing.

![A fault report showing two voltages splitting apart](docs/report.png)

- **Works with any vehicle that has a DBC file.** Tested on definitions for 103 real car networks.
- **Ignores blips.** A fault must last as long as you say before it counts.
- **Spots silence.** If a controller stops talking, you hear about it. Message timing comes from the DBC file, or is learned from a good log.
- **Makes a report you can send.** One HTML file, no internet needed.

## Quick start

Needs Python 3.11 or later.

```
git clone https://github.com/hrk-software/ev-can-monitor
cd ev-can-monitor
pip install .
canmon simulate ride.log --fault bus_voltage_mismatch
canmon report ride.log
```

Open `report.html`.

## Use it on your vehicle

**1. See which signals you have.**

```
canmon signals my_car.dbc
```

**2. Write rules.** Save this as `my_rules.toml`:

```toml
[[rule]]
name = "battery_hot"
when = "PackTempMax > 55"
hold = 0.5            # seconds
severity = "stop"     # or "warn"

[[rule]]
name = "voltage_gap"
when = "abs(PackVoltage - BusVoltage) > 25 and ContactorClosed == 1"
hold = 0.1
severity = "stop"
```

Rules can use signal names, numbers, `+ - * /`, comparisons, `and`, `or`, `not` and `abs()`. A misspelled signal is reported before anything runs.

**3. Check a log or watch the bus.**

```
canmon check drive.blf --dbc my_car.dbc --rules my_rules.toml --healthy good_drive.blf
canmon live --channel can0 --dbc my_car.dbc --rules my_rules.toml
```

It reads `.log`, `.asc`, `.blf`, `.trc` and `.csv`. The exit code is 1 when it finds a stop-level fault, so it fits in scripts and CI.

## Tested

`python -m pytest` runs 42 tests. Each of 7 injected faults must be the only one reported, and on time.

It was also run against the DBC files in [opendbc](https://github.com/commaai/opendbc), [model3dbc](https://github.com/joshwardell/model3dbc) and [leaf_can_bus_messages](https://github.com/dalathegreat/leaf_can_bus_messages): 103 files with 4,137 messages, fed 41,200 random frames, with no crashes. Another 16 files could not be read because they break DBC format rules.

## Limits

- Live mode is tested on a virtual bus, not on a vehicle.
- It only listens. It is a diagnostic tool, not a safety system, and must not control a vehicle.
- The example bike and its limits are made up.
- Two signals with the same name in different messages are treated as one.

Built on [cantools](https://github.com/cantools/cantools) (MIT) and [python-can](https://github.com/hardbyte/python-can) (LGPL-3.0). This project is MIT licensed.
