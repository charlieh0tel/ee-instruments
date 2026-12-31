"""The function generators as a `CwSource`: a sine at a level in dBm into 50
ohm, its offset zero, for a power sensor's calibration (cal_rf_sensor).

The load is set to 50 ohm and the unit to dBm, so the display shows the
level set, which is right into 50 ohm only.  Frequencies are from the
generator's least to a sine's most, and levels those of its amplitudes in
volts peak to peak, inward to 0.01 dB: -22.04 to +23.97 dBm of an HP 33120A
(50 mVpp to 10 Vpp; user's guide 33120-90006, p. 298) and -56.02 to
+23.97 dBm of a Keysight 33500B (1 mVpp to 10 Vpp; data sheet
5991-0692EN, pp. 14 and 16).

The frequency and the level are kept while the output is off, and sent,
in one waveform, when it is turned on; while it is on, each is sent as it
is set.

Level error, by the same pages, of the setting at 1 kHz and then a sine's
flatness relative to 1 kHz:

- 33120A: 1%; 0.1 dB below 100 kHz, 0.15 dB to 1 MHz, and to 15 MHz 0.2 dB,
  or 0.3 dB below 3 Vrms.  The amplitude has 3 digits.
- 33500B: 1% and 1 mVpp, which is 0.2 dB at -20 dBm and 0.5 dB at -30 dBm;
  0.1 dB below 100 kHz, 0.15 dB to 5 MHz, 0.3 dB to 20 MHz.  The amplitude
  has 4 digits.

Neither gives a VSWR (the output impedance is 50 ohm, "fixed" and
nominal), so neither has a file in rf_sensors/generators/.
"""

import math
from abc import abstractmethod
from typing import Self

from ee_instruments import hp_33120a
from ee_instruments.function_generator import Function, Load, Unit, Waveform
from ee_instruments.hp_33120a import HP33120A
from ee_instruments.keysight_33500b import Channel, Keysight33500B
from ee_instruments.signal_generator import CwSource

LOAD_OHMS = 50.0
MW_PER_W = 1e3
# A level limit's steps in 1 dB.
LIMIT_STEPS_PER_DB = 100
# The 33500B's output used.
CHANNEL = 1
# The sine a 33120A is held off at: a burst can hold it, and its amplitude
# is the least.
IDLE_HZ = 1e3
IDLE = Waveform(
    function=Function.SINE,
    load=Load.FIFTY,
    frequency_hz=IDLE_HZ,
    amplitude=HP33120A.AMPLITUDE_RANGE_VPP[0],
    unit=Unit.VPP,
)


def sine_dBm(amplitude_vpp: float) -> float:
    """The power of a sine of an amplitude into 50 ohm."""
    return 10 * math.log10(amplitude_vpp**2 / 8 / LOAD_OHMS * MW_PER_W)


def power_range_dBm(amplitude_range_vpp: tuple[float, float]) -> tuple[float, float]:
    """The levels of a range of amplitudes, inward to 0.01 dB."""
    least, most = (sine_dBm(v) * LIMIT_STEPS_PER_DB for v in amplitude_range_vpp)
    return math.ceil(least) / LIMIT_STEPS_PER_DB, math.floor(most) / LIMIT_STEPS_PER_DB


class FunctionGeneratorSource(CwSource):
    """A function generator's sine."""

    def __init__(self) -> None:
        # None until set.
        self._frequency_hz: float | None = None
        self._power_dBm: float | None = None
        self._on = False

    @abstractmethod
    def _send(self, waveform: Waveform) -> None:
        """Set the waveform, and the output on."""

    @abstractmethod
    def _turn_off(self) -> None: ...

    def set_output(self, on: bool) -> None:
        """Raises ValueError, with nothing sent, for on with no frequency or
        no level set."""
        if on:
            self._send(self._waveform())
        else:
            self._turn_off()
        self._on = on

    def _waveform(self) -> Waveform:
        if self._frequency_hz is None or self._power_dBm is None:
            raise ValueError("no frequency or no level set to turn on at")
        return Waveform(
            function=Function.SINE,
            load=Load.FIFTY,
            frequency_hz=self._frequency_hz,
            amplitude=self._power_dBm,
            unit=Unit.DBM,
        )

    def _set_frequency(self, frequency_hz: float) -> None:
        self._frequency_hz = frequency_hz
        if self._on:
            self._send(self._waveform())

    def _set_power(self, power_dBm: float) -> None:
        self._power_dBm = power_dBm
        if self._on:
            self._send(self._waveform())


class HP33120ASource(FunctionGeneratorSource):
    """It has no output switch: off is `IDLE`, the least level, held off by a
    burst (`hp_33120a.hold_commands()`).  Nothing is read but the error
    queue, so it is sent whatever the generator had, and after an
    interrupted read."""

    FREQUENCY_RANGE_HZ = (
        HP33120A.MIN_FREQUENCY_HZ,
        HP33120A.MAX_FREQUENCY_HZ[Function.SINE],
    )
    POWER_RANGE_DBM = power_range_dBm(HP33120A.AMPLITUDE_RANGE_VPP)

    def __init__(self, generator: HP33120A) -> None:
        super().__init__()
        self.generator = generator

    def open(self) -> Self:
        self.generator.open()
        return self

    def close(self) -> None:
        self.generator.close()

    def reset(self) -> None:
        """Nothing is sent: after *RST the output is on, 100 mVpp at 1 kHz
        (-16 dBm; user's guide, p. 123)."""

    def preset(self) -> None:
        """The output off.  The burst that holds it ends any other
        modulation (user's guide, BM:STATe)."""
        self.set_output(False)

    def _send(self, waveform: Waveform) -> None:
        """By APPLy, which ends the burst."""
        self.generator.set(*hp_33120a.commands(waveform))

    def _turn_off(self) -> None:
        self.generator.set(
            *hp_33120a.commands(IDLE),
            *hp_33120a.hold_commands(function=IDLE.function, frequency_hz=IDLE_HZ),
        )


class Keysight33500BSource(FunctionGeneratorSource):
    """Output `CHANNEL`."""

    FREQUENCY_RANGE_HZ = (
        Channel.MIN_FREQUENCY_HZ,
        Channel.MAX_FREQUENCY_HZ[Function.SINE],
    )
    POWER_RANGE_DBM = power_range_dBm(Channel.AMPLITUDE_RANGE_VPP)

    def __init__(self, generator: Keysight33500B) -> None:
        super().__init__()
        self.generator = generator
        self.channel = generator.channel(channel=CHANNEL)

    def open(self) -> Self:
        self.generator.open()
        return self

    def close(self) -> None:
        self.generator.close()

    def reset(self) -> None:
        """*RST: both outputs off, no modulation, no voltage limits (guide
        33500-90901, "Factory Reset State")."""
        self.generator.reset()

    def preset(self) -> None:
        """The output off; the settings are reset()'s."""
        self.set_output(False)

    def _send(self, waveform: Waveform) -> None:
        self.channel.set_waveform(waveform)
        self.channel.set_output(True)

    def _turn_off(self) -> None:
        self.channel.set_output(False)
