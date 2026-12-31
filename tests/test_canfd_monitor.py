"""canfd_monitor against a fake scope: what it saves, and when it asks for
the lister."""

from pathlib import Path

import pytest
from fake_scope import FakeScope
from fake_scpi import FakeManager

from ee_instruments import canfd_monitor, csv_comments
from ee_instruments.keysight_mso import KeysightMSO

PNG = b"\x89PNG"
LISTER = "1,CRC\n"
COUNT = ":SBUS1:CAN:COUNt"
# The scope's resource: given, and in the settings.
RESOURCE = "TCPIP::scope::5025::SOCKET"
SETTINGS_RESOURCE = "TCPIP::settings-scope::5025::SOCKET"


@pytest.fixture
def scope(monkeypatch: pytest.MonkeyPatch) -> FakeScope:
    """A scope canfd_monitor opens, with no probe identified on channel 1,
    counting 7 frames and no faults; its screenshot is PNG and its lister
    LISTER."""
    resource = FakeScope()
    resource.answers |= {
        ":MTESt:ENABle?": "0",
        ":CHANnel1:PROBe:ID?": "NONE",
        ":CHANnel1:PROBe?": "+1.00E+00",
        ":CHANnel1:IMPedance?": "ONEM",
        f"{COUNT}:TOTal?": "+7",
        f"{COUNT}:ERRor?": "+0",
        f"{COUNT}:SPEC?": "+0",
        f"{COUNT}:OVERload?": "+0",
        f"{COUNT}:UTILization?": "+8.28E+01",
    }
    manager = FakeManager(resource)
    monkeypatch.setattr("pyvisa.ResourceManager", lambda _: manager)
    monkeypatch.setattr(KeysightMSO, "get_png", lambda self: PNG)
    return resource


def monitor(
    monkeypatch: pytest.MonkeyPatch,
    outdir: Path,
    *arguments: str,
    resource: tuple[str, ...] = ("--resource", RESOURCE),
) -> int:
    """Run for two readings, saving to outdir."""
    argv = ["canfd_monitor", "1M", "2M", *resource]
    argv += ["--seconds", "0.02", "--interval", "0.01", "-o", str(outdir)]
    monkeypatch.setattr("sys.argv", [*argv, *arguments])
    return canfd_monitor.main()


def test_monitor_opens_the_settings_scope_left_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scope: FakeScope
) -> None:
    manager = FakeManager(scope)
    monkeypatch.setattr("pyvisa.ResourceManager", lambda _: manager)
    config = tmp_path / "instruments.toml"
    config.write_text(f'[keysight_mso]\nresource = "{SETTINGS_RESOURCE}"\n')
    runs = tmp_path / "runs"
    assert monitor(monkeypatch, runs, resource=("--config", str(config))) == 0
    assert manager.opened[0][0] == SETTINGS_RESOURCE


def saved(outdir: Path) -> dict[str, Path]:
    """The files saved, by what follows the run's stem."""
    return {path.name.split("monitor-")[1][13:]: path for path in outdir.iterdir()}


def test_monitor_saves_the_totals_and_the_screen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scope: FakeScope
) -> None:
    assert monitor(monkeypatch, tmp_path) == 0
    files = saved(tmp_path)
    assert sorted(files) == [".csv", ".png"]
    assert files[".png"].read_bytes() == PNG
    lines = files[".csv"].read_text().splitlines()
    assert lines.pop(0) == csv_comments.revision().rstrip()
    assert lines[0] == "wall_s,frames,error_frames,spec_errors,overload,utilization"
    assert lines[-1].split(",")[1:] == ["7", "0", "0", "0", "82.8"]
    assert ":SBUS1:CAN:TRIGger ALLerrors" in scope.written
    assert scope.written[-1] != ":LISTer:DATA?"
    assert not scope.armed


def test_monitor_does_not_ask_for_a_lister_when_nothing_triggered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scope: FakeScope
) -> None:
    # Stuff errors counted, and the trigger on CRC errors: no acquisition,
    # and the lister query would never be answered.
    scope.answers[f"{COUNT}:SPEC?"] = "+3"
    asked = []
    monkeypatch.setattr(KeysightMSO, "get_lister", lambda self: asked.append(1))
    assert monitor(monkeypatch, tmp_path, "--trigger", "CRCerror") == 0
    assert not asked
    assert sorted(saved(tmp_path)) == [".csv", ".png"]


def test_monitor_saves_the_lister_once_triggered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scope: FakeScope
) -> None:
    counts = KeysightMSO.can_counts

    def fault(self: KeysightMSO) -> dict[str, float]:
        """A fault comes, and triggers, before the totals are read."""
        scope.trigger()
        return counts(self)

    monkeypatch.setattr(KeysightMSO, "can_counts", fault)
    monkeypatch.setattr(KeysightMSO, "get_lister", lambda self: LISTER)
    assert monitor(monkeypatch, tmp_path) == 0
    assert saved(tmp_path)["-lister.csv"].read_text() == LISTER


def test_monitor_saves_the_totals_before_asking_for_the_screen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scope: FakeScope
) -> None:
    def unanswered(self: KeysightMSO) -> bytes:
        raise TimeoutError(":DISP:DATA?")

    monkeypatch.setattr(KeysightMSO, "get_png", unanswered)
    with pytest.raises(TimeoutError):
        monitor(monkeypatch, tmp_path)
    files = saved(tmp_path)
    assert sorted(files) == [".csv"]
    assert len(files[".csv"].read_text().splitlines()) > 1


def test_monitor_refuses_a_sample_point_before_opening_the_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    scope: FakeScope,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        monitor(monkeypatch, tmp_path, "--dsp", "95")
    assert "data sample point 95.0 % not from 30.0 to 90.0" in capsys.readouterr().err
    assert scope.written == []


def test_monitor_takes_si_prefixes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scope: FakeScope
) -> None:
    arguments = ("--seconds", "20m", "--interval", "10m", "--level", "-700m")
    assert monitor(monkeypatch, tmp_path, *arguments) == 0
    assert sorted(saved(tmp_path)) == [".csv", ".png"]
