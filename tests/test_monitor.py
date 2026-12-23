import can
import pytest

from canmon.__main__ import main
from canmon.monitor import DBC, Monitor, load_database, periods
from canmon.report import build
from canmon.rules import RuleError, compile_rule
from canmon.simulate import FAULTS, ride


def faults(**kw):
    return [e for e in Monitor().run(ride(**kw)) if e.active]


@pytest.mark.parametrize("seed", range(5))
def test_healthy_ride_is_quiet(seed):
    assert faults(seconds=30, seed=seed) == []


@pytest.mark.parametrize("fault", FAULTS)
def test_each_fault_is_caught_alone_and_on_time(fault):
    events = faults(seconds=8, fault=fault, at=4)
    assert [e.fault for e in events] == [fault]
    hold = {r.name: r.hold for r in Monitor().rules}.get(fault, 0.05)
    assert 0 <= events[0].time - 4 <= hold + 0.11  # hold time plus one period of the slowest message


def test_single_frame_glitches_are_ignored():
    assert faults(seconds=30, glitch_rate=0.02) == []


def test_fault_clears_when_the_message_returns():
    frames = [f for f in ride(6) if not (f.arbitration_id == 512 and 2 <= f.timestamp < 3)]
    assert [(e.fault, e.active) for e in Monitor().run(frames)] == [
        ("lost_InverterStatus", True), ("lost_InverterStatus", False)]


def test_unknown_and_short_frames_do_not_crash():
    monitor = Monitor()
    monitor.feed(can.Message(timestamp=0, arbitration_id=0x7FF, data=[1, 2]))
    monitor.feed(can.Message(timestamp=0, arbitration_id=256, data=[1], is_extended_id=False))
    assert monitor.unknown == 2 and not monitor.active


@pytest.mark.parametrize("ext", ["log", "asc", "blf"])
def test_log_round_trip(tmp_path, capsys, ext):
    path = str(tmp_path / f"ride.{ext}")
    assert main(["simulate", path, "--fault", "isolation_low", "--seconds", "4"]) == 0
    assert main(["check", path]) == 1
    assert "STOP   isolation_low" in capsys.readouterr().out
    assert main(["simulate", path, "--seconds", "4"]) == 0
    assert main(["check", path]) == 0


def test_missing_log(capsys):
    assert main(["check", "missing.log"]) == 2


SIGNALS = {"A", "B"}


@pytest.mark.parametrize("when,signals,expected", [
    ("A > 1", {"A": 2}, True), ("1 < A <= 3", {"A": 4}, False), ("abs(A - B) > 2", {"A": 1, "B": 5}, True),
    ("not A == 1 or B > 0", {"A": 1, "B": 0}, False), ("A * 2 + 1 >= B / 2", {"A": 1, "B": 6}, True), ("A == -1", {"A": -1}, True)])
def test_rule_expressions(when, signals, expected):
    assert bool(compile_rule({"name": "r", "when": when}, SIGNALS).test(signals)) is expected


@pytest.mark.parametrize("raw", [
    {"when": "A > 1"}, {"name": "r"}, {"name": "r", "when": "A >"}, {"name": "r", "when": "C > 1"}, {"name": "r", "when": "A"}, {"name": "r", "when": "1 > 0"},
    {"name": "r", "when": "__import__('os').system('x') == 0"}, {"name": "r", "when": "A.b > 1"}, {"name": "r", "when": "A ** 9 > 1"},
    {"name": "r", "when": "A > 1", "severity": "bad"}, {"name": "r", "when": "A > 1", "hold": -1}, {"name": "r", "when": "A > 1", "holds": 1}])
def test_bad_rules_are_explained(raw):
    with pytest.raises(RuleError):
        compile_rule(raw, SIGNALS)


def test_message_timing_is_learned_from_a_healthy_log():
    learned = periods(ride(10))
    assert {k: round(v) for k, v in learned.items()} == {256: 20, 257: 100, 512: 10, 768: 10}
    events = [e.fault for e in Monitor(cycles=learned).run(ride(8, "lost_InverterStatus", at=4)) if e.active]
    assert events == ["lost_InverterStatus"]


def test_report_shows_the_fault_and_escapes_names(tmp_path):
    page, events = build(ride(8, "bus_voltage_mismatch", at=4), Monitor(), "<script>x</script>")
    assert "bus_voltage_mismatch" in page and page.count("<svg") == 2 and "<script>" not in page
    assert "No faults" in build(ride(2), Monitor(), "ok")[0]
    log, out = str(tmp_path / "r.log"), tmp_path / "r.html"
    main(["simulate", log, "--fault", "isolation_low", "--seconds", "4"])
    assert main(["report", log, "--out", str(out)]) == 1 and out.read_text().startswith("<!doctype html>")


def test_mistakes_give_a_clear_message(tmp_path, capsys):
    bad = tmp_path / "bad.dbc"
    bad.write_text("not a dbc")
    log = str(tmp_path / "r.log")
    main(["simulate", log, "--seconds", "1"])
    (tmp_path / "r.toml").write_text("[[rule]]\nname='x'\nwhen='Nope > 1'")
    junk = tmp_path / "junk.asc"
    junk.write_bytes(b"\x00\xff" * 50)
    for args in (["check", log, "--dbc", str(bad), "--rules", "x"], ["check", log, "--rules", str(tmp_path / "r.toml")],
                 ["check", log, "--rules", "missing.toml"], ["live", "--interface", "nonsense"]):
        assert main(args) == 2, args
        assert capsys.readouterr().err.startswith("canmon: ")
    assert main(["check", str(junk)]) in (0, 2)


def test_live_bus():
    with can.Bus(interface="virtual", channel="t1") as sender:
        import threading
        import time

        def send():
            time.sleep(0.3)
            for f in ride(1.0, "isolation_low", at=0.5):
                f.timestamp = 0
                sender.send(f)
                time.sleep(0.0005)
        thread = threading.Thread(target=send)
        thread.start()
        code = main(["live", "--interface", "virtual", "--channel", "t1", "--idle", "1", "--rules", str(DBC.with_suffix(".toml"))])
        thread.join()
    assert code in (0, 1)


def test_signals_lists_names(capsys):
    assert main(["signals", str(DBC)]) == 0
    assert "PackVoltage [V]" in capsys.readouterr().out and load_database()
