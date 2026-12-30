import argparse
from pathlib import Path

import pytest

from ee_instruments import cli, config
from ee_instruments.config import Config, ConfigError

RESOURCE = "TCPIP::gateway.example::gpib0,18::INSTR"
GIVEN = "GPIB0::18::INSTR"
SETTINGS = f'[hp_8560e]\nresource = "{RESOURCE}"\n[hp_436a]\nresource = 13\n'


def settings(tmp_path: Path, text: str = SETTINGS) -> Path:
    path = tmp_path / "instruments.toml"
    path.write_text(text)
    return path


def test_the_default_path_is_under_xdg_config_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(config.XDG_CONFIG_HOME, str(tmp_path))
    expected = tmp_path / "ee-instruments" / "instruments.toml"
    assert config.default_path() == expected


@pytest.mark.parametrize("set_empty", [False, True])
def test_the_default_path_without_xdg_config_home_is_in_dot_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, set_empty: bool
) -> None:
    if set_empty:
        monkeypatch.setenv(config.XDG_CONFIG_HOME, "")
    else:
        monkeypatch.delenv(config.XDG_CONFIG_HOME)
    monkeypatch.setenv("HOME", str(tmp_path))
    expected = tmp_path / ".config" / "ee-instruments" / "instruments.toml"
    assert config.default_path() == expected


def test_a_setting_is_read(tmp_path: Path) -> None:
    assert Config.load(settings(tmp_path)).resource("hp_8560e") == RESOURCE


def test_the_default_file_is_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(config.XDG_CONFIG_HOME, str(tmp_path))
    (tmp_path / "ee-instruments").mkdir()
    settings(tmp_path / "ee-instruments")
    assert Config.load().resource("hp_8560e") == RESOURCE


def test_no_file_at_the_default_has_no_settings() -> None:
    path = config.default_path()
    loaded = Config.load()
    assert not loaded.found
    with pytest.raises(ConfigError) as raised:
        loaded.resource("hp_8560e")
    assert str(raised.value) == f"no [hp_8560e] resource: {path} does not exist"


@pytest.mark.parametrize(
    ("section", "key"), [("hp_8560e", "host"), ("hp_8753a", "resource")]
)
def test_a_missing_key_is_refused_naming_it_and_the_file(
    tmp_path: Path, section: str, key: str
) -> None:
    path = settings(tmp_path)
    with pytest.raises(ConfigError) as raised:
        Config.load(path).string(section, key)
    assert str(raised.value) == f"no [{section}] {key} in {path}"


def test_a_setting_not_a_string_is_refused(tmp_path: Path) -> None:
    path = settings(tmp_path)
    with pytest.raises(ConfigError) as raised:
        Config.load(path).resource("hp_436a")
    assert str(raised.value) == f"{path}: [hp_436a]: resource is not a string: 13"


def test_a_section_not_a_table_is_refused(tmp_path: Path) -> None:
    path = settings(tmp_path, 'hp_8560e = "x"\n')
    with pytest.raises(ConfigError, match=r"\[hp_8560e\] is not an object"):
        Config.load(path).resource("hp_8560e")


OPTIONAL = '[labjack_t7]\nhost = "t7.example"\nserial = 470000000\n'


def test_an_optional_setting_is_read(tmp_path: Path) -> None:
    loaded = Config.load(settings(tmp_path, OPTIONAL))
    assert loaded.optional_string("labjack_t7", "host") == "t7.example"
    assert loaded.optional_whole("labjack_t7", "serial") == 470000000


@pytest.mark.parametrize(("section", "key"), [("labjack_t7", "port"), ("x", "host")])
def test_an_optional_setting_missing_is_none(
    tmp_path: Path, section: str, key: str
) -> None:
    loaded = Config.load(settings(tmp_path, OPTIONAL))
    assert loaded.optional_string(section, key) is None
    assert loaded.optional_whole(section, key) is None


def test_a_file_given_that_is_not_there_is_refused(tmp_path: Path) -> None:
    none = tmp_path / "none.toml"
    with pytest.raises(ConfigError) as raised:
        Config.load(none)
    assert str(raised.value) == f"{none}: no such file"


def test_an_optional_setting_without_a_file_is_none() -> None:
    loaded = Config.load()
    assert loaded.optional_string("labjack_t7", "host") is None
    assert loaded.optional_whole("labjack_t7", "serial") is None


def test_an_optional_setting_of_the_wrong_type_is_refused(tmp_path: Path) -> None:
    path = settings(tmp_path, OPTIONAL)
    loaded = Config.load(path)
    with pytest.raises(ConfigError) as raised:
        loaded.optional_string("labjack_t7", "serial")
    assert str(raised.value) == (
        f"{path}: [labjack_t7]: serial is not a string: 470000000"
    )
    with pytest.raises(ConfigError) as raised:
        loaded.optional_whole("labjack_t7", "host")
    assert str(raised.value) == (
        f"{path}: [labjack_t7]: host is not a whole number: 't7.example'"
    )


def test_an_optional_setting_of_a_section_not_a_table_is_refused(
    tmp_path: Path,
) -> None:
    path = settings(tmp_path, 'labjack_t7 = "x"\n')
    with pytest.raises(ConfigError, match=r"\[labjack_t7\] is not an object"):
        Config.load(path).optional_string("labjack_t7", "host")


def test_missing_names_the_settings_and_the_file(tmp_path: Path) -> None:
    path = settings(tmp_path)
    assert str(Config.load(path).missing("[x] a or b")) == f"no [x] a or b in {path}"
    assert str(Config.load().missing("[x] a or b")) == (
        f"no [x] a or b: {config.default_path()} does not exist"
    )


def test_a_file_not_toml_is_refused(tmp_path: Path) -> None:
    path = settings(tmp_path, "[hp_8560e\n")
    with pytest.raises(ConfigError, match=f"^{path}: "):
        Config.load(path)


def parsed(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.add_config_argument(parser)
    parser.add_argument("--analyzer")
    return parser.parse_args(argv)


def test_the_option_given_is_used_and_the_file_not_read(tmp_path: Path) -> None:
    path = settings(tmp_path, "not TOML")
    args = parsed(["--config", str(path), "--analyzer", GIVEN])
    assert cli.setting(args.analyzer, args, section="hp_8560e", key="resource") == (
        GIVEN
    )


def test_without_the_option_the_config_given_is_read(tmp_path: Path) -> None:
    args = parsed(["--config", str(settings(tmp_path))])
    assert cli.setting(None, args, section="hp_8560e", key="resource") == RESOURCE


def test_without_the_option_or_config_the_default_file_is_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(config.XDG_CONFIG_HOME, str(tmp_path))
    with pytest.raises(ConfigError, match="does not exist"):
        cli.setting(None, parsed([]), section="hp_8560e", key="resource")
    (tmp_path / "ee-instruments").mkdir()
    settings(tmp_path / "ee-instruments")
    assert cli.setting(None, parsed([]), section="hp_8560e", key="resource") == (
        RESOURCE
    )


def test_a_config_error_is_reported_in_a_line(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def main() -> int:
        args = parsed(["--config", str(tmp_path / "none.toml")])
        cli.setting(None, args, section="hp_8560e", key="resource")
        return 0

    monkeypatch.setattr("sys.argv", ["hp_8560e"])
    assert cli.run(main) == cli.FAILED
    assert capsys.readouterr().err == (
        f"hp_8560e: {tmp_path / 'none.toml'}: no such file\n"
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("cal/one.json", "{dir}/cal/one.json"),
        ("/elsewhere/one.json", "/elsewhere/one.json"),
        ("~/one.json", "{home}/one.json"),
    ],
)
def test_a_path_setting_is_relative_to_the_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str, expected: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = settings(tmp_path, f'[hp_4263b]\ncalibration = "{value}"\n')
    found = Config.load(path).optional_path("hp_4263b", config.CALIBRATION)
    assert found == Path(expected.format(dir=tmp_path, home=tmp_path / "home"))


def test_a_path_setting_missing_is_none(tmp_path: Path) -> None:
    found = Config.load(settings(tmp_path)).optional_path("hp_4263b", "calibration")
    assert found is None


def test_a_path_setting_not_a_string_is_refused(tmp_path: Path) -> None:
    path = settings(tmp_path, "[hp_4263b]\ncalibration = 1\n")
    with pytest.raises(ConfigError, match="calibration"):
        Config.load(path).optional_path("hp_4263b", "calibration")


CALIBRATED = '[hp_4263b]\ncalibration = "fixture.json"\nfixture = "0001"\n'


def calibration_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.add_config_argument(parser)
    cli.add_calibration_arguments(parser, section="hp_4263b")
    return parser.parse_args(argv)


@pytest.mark.parametrize(
    ("argv", "given", "expected"),
    [
        ([], None, "{dir}/fixture.json"),
        (["--calibration", "other.json"], None, "other.json"),
        (["--no-calibration"], None, None),
        (["--no-calibration"], "verb.json", "verb.json"),
        (["--calibration", "other.json"], "verb.json", "verb.json"),
    ],
)
def test_the_calibration_is_the_verb_s_the_option_s_or_the_settings(
    tmp_path: Path, argv: list[str], given: str | None, expected: str | None
) -> None:
    args = calibration_args(["--config", str(settings(tmp_path, CALIBRATED)), *argv])
    found = cli.calibration(
        None if given is None else Path(given), args, section="hp_4263b"
    )
    assert found == (None if expected is None else Path(expected.format(dir=tmp_path)))


def test_without_a_setting_there_is_no_calibration(tmp_path: Path) -> None:
    args = calibration_args(["--config", str(settings(tmp_path))])
    assert cli.calibration(None, args, section="hp_4263b") is None
    assert cli.fixture(args, section="hp_4263b") is None


def test_calibration_and_no_calibration_are_refused_together() -> None:
    with pytest.raises(SystemExit):
        calibration_args(["--calibration", "one.json", "--no-calibration"])


@pytest.mark.parametrize(
    ("argv", "expected"), [([], "0001"), (["--fixture", "0002"], "0002")]
)
def test_the_fixture_is_the_option_s_or_the_settings(
    tmp_path: Path, argv: list[str], expected: str
) -> None:
    args = calibration_args(["--config", str(settings(tmp_path, CALIBRATED)), *argv])
    assert cli.fixture(args, section="hp_4263b") == expected


@pytest.mark.parametrize("argv", [[], ["--no-calibration"]])
def test_a_required_calibration_missing_is_refused(
    tmp_path: Path, argv: list[str]
) -> None:
    args = calibration_args(["--config", str(settings(tmp_path)), *argv])
    with pytest.raises(ConfigError, match=r"no calibration file: .*\[hp_4263b\]"):
        cli.required_calibration(None, args, section="hp_4263b")


NAMED = f"""
[keysight_53230a]
resource = "{RESOURCE}"
nicknames = ["53230a", "counter"]
[keysight_mso]
resource = "{GIVEN}"
nicknames = ["counter"]
[e5810a]
host = "gateway.example"
nicknames = ["gateway"]
"""


@pytest.mark.parametrize(
    ("name", "expected"),
    [("keysight_53230a", RESOURCE), ("53230a", RESOURCE), ("keysight_mso", GIVEN)],
)
def test_a_resource_is_found_by_its_table_or_nickname(
    tmp_path: Path, name: str, expected: str
) -> None:
    args = parsed(["--config", str(settings(tmp_path, NAMED)), "--analyzer", name])
    assert cli.resource(args.analyzer, args, section="hp_8560e") == expected


@pytest.mark.parametrize("name", ["53230A", "msox4054a", "gateway", "e5810a", ""])
def test_a_name_of_no_resource_is_refused_with_those_there(
    tmp_path: Path, name: str
) -> None:
    path = settings(tmp_path, NAMED)
    with pytest.raises(ConfigError) as refused:
        Config.load(path).named_resource(name)
    assert str(refused.value) == (
        f"no instrument named {name!r} (names: keysight_53230a, 53230a, counter,"
        f" keysight_mso) in {path}"
    )


def test_a_name_of_two_instruments_is_refused(tmp_path: Path) -> None:
    with pytest.raises(
        ConfigError,
        match=r"'counter' names more than one: \[keysight_53230a\], \[keysight_mso\]",
    ):
        Config.load(settings(tmp_path, NAMED)).named_resource("counter")


@pytest.mark.parametrize("nicknames", ['"53230a"', "[53230]"])
def test_nicknames_not_a_list_of_strings_are_refused(
    tmp_path: Path, nicknames: str
) -> None:
    text = f'[hp_8560e]\nresource = "{RESOURCE}"\nnicknames = {nicknames}\n'
    with pytest.raises(ConfigError, match=r"\[hp_8560e\]: nicknames is not"):
        Config.load(settings(tmp_path, text)).named_resource("53230a")


def test_a_resource_given_is_used_and_the_file_not_read(tmp_path: Path) -> None:
    path = settings(tmp_path, "not TOML")
    args = parsed(["--config", str(path), "--analyzer", GIVEN])
    assert cli.resource(args.analyzer, args, section="hp_8560e") == GIVEN
