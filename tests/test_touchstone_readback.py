"""What touchstone() writes, read back by scikit-rf: a reader that is not
this repository's."""

from pathlib import Path

import numpy as np
import skrf

from ee_instruments.touchstone import TWO_PORT_ORDER, touchstone

FREQUENCIES_HZ = [300e3, 1.5e9, 3e9]
# A value a frequency, none of them round.
S11 = [0.1 + 0.2j, -0.3 + 0.4j, 0.5 - 0.6j]
S21 = [0.91 - 0.02j, 0.83 - 0.31j, 0.007 + 1e-9j]
S12 = [0.9 - 0.03j, 0.8 - 0.3j, 1.25e-7 - 0.004j]
S22 = [-0.11 + 0.12j, 0.13 - 0.14j, -0.15 - 0.16j]


def read(tmp_path: Path, name: str, text: str) -> skrf.Network:
    file = tmp_path / name
    file.write_text(text, encoding="ascii")
    return skrf.Network(str(file))


def test_a_one_port_file_reads_back_as_written(tmp_path: Path) -> None:
    network = read(tmp_path, "device.s1p", touchstone(FREQUENCIES_HZ, [S11]))
    assert network.nports == 1
    assert np.array_equal(network.f, FREQUENCIES_HZ)
    assert np.array_equal(network.s[:, 0, 0], S11)
    assert np.array_equal(network.z0, np.full((3, 1), 50.0))


def test_a_two_port_file_reads_back_with_s21_and_s12_in_their_places(
    tmp_path: Path,
) -> None:
    assert TWO_PORT_ORDER == ("S11", "S21", "S12", "S22")
    text = touchstone(FREQUENCIES_HZ, [S11, S21, S12, S22])
    network = read(tmp_path, "device.s2p", text)
    assert network.nports == 2
    assert np.array_equal(network.f, FREQUENCIES_HZ)
    # s[frequency, to, from], ports from 0: S21 is s[:, 1, 0].
    assert np.array_equal(network.s[:, 0, 0], S11)
    assert np.array_equal(network.s[:, 1, 0], S21)
    assert np.array_equal(network.s[:, 0, 1], S12)
    assert np.array_equal(network.s[:, 1, 1], S22)


def test_the_reference_impedance_and_the_comments_read_back(tmp_path: Path) -> None:
    text = touchstone(
        FREQUENCIES_HZ,
        [S11],
        comments=["HP 8753A", "S11 corrected"],
        reference_ohm=75.0,
    )
    network = read(tmp_path, "device.s1p", text)
    assert np.array_equal(network.z0, np.full((3, 1), 75.0))
    assert [line.strip() for line in network.comments.splitlines()] == [
        "revision: abc1234",
        "HP 8753A",
        "S11 corrected",
    ]
