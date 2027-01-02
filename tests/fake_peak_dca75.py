"""A DCA75 as peak_dca75.Transport has it: its frames, and a part on its
leads simulated by what current it draws."""

import struct
from collections.abc import Callable

from ee_instruments.peak_dca75 import Command, GateStatus
from ee_instruments.peak_dca75_results import Config

FRAME = 64
SERIAL = "097139"
MT2_OHM = 559.066
# Replies of the DCA75 of SERIAL, firmware 0029, with a 2N3867S (PNP) on it:
# red C, green E, blue B.
TRANSISTOR = bytes.fromhex(
    "8502010941000000003b332c3fab8b1c3f9dfd9f405b3c803f45036c42cd07a040"
    "c088153dde1ba04031f27e3f00000000cf3f194103" + "00" * 10
)
CALIBRATION = bytes.fromhex(
    "fb188444e9d3fd4530266747b80ee34834c40b4499e5d5400f0ad540238ad540eefe9040000209df"
)
# The states' bytes.
IDLE, TESTING, TESTED, ACKNOWLEDGED = 0, 1, 2, 0x80
ON_RESISTORS = {1: 1056.78, 2: 8122.49, 3: 59174.19, 4: 465013.75}


class FakeDca75:
    """Answers each frame, and keeps those sent."""

    def __init__(self, *, firmware: int = 0x0029, result: bytes = TRANSISTOR) -> None:
        self.firmware = firmware
        self.result = result
        self.state = IDLE
        # Exchanges from now on that time out, as while it tests.
        self.silent = 0
        # Exchanges a test started is silent for.
        self.test_silence = 2
        # Exchanges the supply takes to come up.
        self.supply_delay = 0
        self.sent: list[bytes] = []
        self.closed = False
        # Raised once by the first frame of a command.
        self.failures: dict[Command, BaseException] = {}
        # The float every voltage converts to.
        self.volts = [0.0] * 13

    def exchange(self, frame: bytes, *, timeout_s: float) -> bytes:
        assert len(frame) == FRAME and not self.closed
        self.sent.append(frame)
        command = Command(frame[0])
        if (failure := self.failures.pop(command, None)) is not None:
            raise failure
        if self.silent:
            self.silent -= 1
            raise TimeoutError("no answer")
        return self.reply(command, frame).ljust(FRAME, b"\0")

    def send(self, frame: bytes, *, timeout_s: float) -> None:
        assert len(frame) == FRAME and not self.closed
        self.sent.append(frame)

    def reply(self, command: Command, frame: bytes) -> bytes:
        match command:
            case Command.STATE:
                answer = bytes([command, 0, self.state]) + struct.pack(
                    "<HH12sf", 1, self.firmware, SERIAL.encode("utf-16-le"), MT2_OHM
                )
                if frame[2]:
                    self.state = frame[2]
                return answer
            case Command.TEST if frame[1] == 1:
                self.state = TESTED
                self.silent = self.test_silence
            case Command.TEST:
                return self.result
            case Command.CALIBRATION:
                assert not any(frame[1:])
                return bytes([command, 0]) + CALIBRATION
            case Command.SUPPLY_UP:
                self.supply_delay -= 1
                return bytes([command, self.supply_delay < 0])
            case Command.GATE_RESISTOR:
                return frame[:3] + struct.pack("<f", ON_RESISTORS[frame[2]])
            case Command.ADCS:
                return frame[:5] + struct.pack("<13f", *self.volts)
            case _:
                pass
        return frame

    def close(self) -> None:
        self.closed = True

    def commands(self) -> list[Command]:
        """The commands sent, in order."""
        return [Command(frame[0]) for frame in self.sent]


# The current into main terminal 2, mA, by its voltage and the gate's, V,
# and the gate's current, mA; a P part's with their signs reversed.
Law = Callable[[float, float, float], float]
STEPS = 60


def transistor(*, hfe: float = 50.0, leak_ma: float = 0.0) -> Law:
    """A transistor that saturates below 0.2 V, and takes a VBE of 0.6 V as
    1 mA at any IB there is, a decade for each 60 mV."""

    def law(v21: float, vg1: float, ig_ma: float) -> float:
        on = hfe * ig_ma if ig_ma else 10 ** ((vg1 - 0.6) / 0.06)
        return (on + leak_ma) * min(max(v21, 0.0) / 0.2, 1.0)

    return law


def channel(*, threshold_v: float, ms_per_v: float = 10.0) -> Law:
    """A MOSFET or a JFET: a square law, and below it a resistance."""

    def law(v21: float, vg1: float, ig_ma: float) -> float:
        over = max(vg1 - threshold_v, 0.0)
        across = min(max(v21, 0.0), over)
        return ms_per_v * (over - across / 2) * across

    return law


class FakePart(FakeDca75):
    """A DCA75 that drives a part of `config` which draws what `law` says,
    from the DACs as they are set."""

    def __init__(
        self, law: Law, *, config: Config = Config.P_21G, result: bytes = TRANSISTOR
    ) -> None:
        super().__init__(result=result)
        self.law = law
        self.config = config
        self.sign = -1 if config.is_p else 1
        self.dacs = [0.0, 0.0, 0.0]
        self.gate_ohm = ON_RESISTORS[1]
        # The gate drive in use: its command, and what it holds.
        self.drive: Command | None = None
        self.held = 0.0
        # What a shot answers, and the shots until one fails.
        self.status = GateStatus.ACQUIRED
        self.shots_left = 1000000

    def reply(self, command: Command, frame: bytes) -> bytes:
        match command:
            case Command.VOLTS:
                volts, channel = struct.unpack_from("<fB", frame, 2)
                self.dacs[channel] = volts
                if channel == 2:
                    self.drive = None
            case Command.ALL_VOLTS:
                self.dacs = list(struct.unpack_from("<3f", frame, 2))
                self.drive = None
            case Command.LEADS_SAFE:
                self.drive = None
            case Command.GATE_RESISTOR:
                self.gate_ohm = ON_RESISTORS[frame[2]]
            case Command.GATE_CURRENT | Command.GATE_VOLTAGE:
                return self.gate(command, frame)
            case Command.ADCS:
                self.convert()
            case _:
                pass
        return super().reply(command, frame)

    def gate(self, command: Command, frame: bytes) -> bytes:
        mode = frame[2]
        at, size = (3, 8) if command is Command.GATE_CURRENT else (4, 9)
        if mode in (1, 7, 8):
            self.drive = command
            (self.held,) = struct.unpack_from("<f", frame, at)
        elif mode == 0:
            self.drive = None
        elif mode in (5, 6):
            self.shots_left -= 1
        status = self.status if self.shots_left >= 0 else GateStatus.TIMED_OUT
        return frame[: size + 1] + bytes([status])

    def convert(self) -> None:
        """The voltages of the part's operating point, by bisection."""
        common, high, base = self.dacs
        supply = self.sign * (high - common)
        gate = self.sign * self.held
        held = self.drive is not None
        ig_ma = gate if self.drive is Command.GATE_CURRENT else 0.0
        vg1 = gate if self.drive is Command.GATE_VOLTAGE else 0.0
        if not held:
            vg1 = self.sign * (base - common)
        least, most = 0.0, max(supply, 0.0)
        for _ in range(STEPS):
            v21 = (least + most) / 2
            if self.law(v21, vg1, ig_ma) * MT2_OHM / 1000 > supply - v21:
                most = v21
            else:
                least = v21
        v21 = (least + most) / 2
        mt2 = common + self.sign * v21
        gate_v = common + self.sign * (vg1 or (0.65 if ig_ma else 0.0))
        set_gate = gate_v + self.sign * ig_ma * self.gate_ohm / 1000
        at = {"1": common, "2": mt2, "G": gate_v}
        leads = self.config.leads(one="1", two="2", gate="G")
        self.volts = [0.0] * 5 + [set_gate, gate_v, common, high, mt2]
        self.volts += [at[lead] for lead in leads]


class FakeRegulator(FakePart):
    """A regulator of `vout_v` that needs 1 V more than that, and takes 3 mA
    to its ground once it has any."""

    def __init__(self, *, config: Config, vout_v: float, result: bytes) -> None:
        super().__init__(lambda *_: 0.0, config=config, result=result)
        self.vout_v = vout_v

    def convert(self) -> None:
        given, ground_set, load = self.dacs
        iq_ma = 3.0 if abs(ground_set - given) > 2 else 0.0
        ground = ground_set - self.sign * iq_ma * MT2_OHM / 1000
        vin = self.sign * (ground - given)
        out = ground - self.sign * min(max(vin - 1, 0.0), self.vout_v)
        at = {"in": given, "ground": ground, "out": out}
        self.volts = [0.0] * 5 + [load, out, given, ground_set, ground]
        self.volts += [
            at[x] for x in self.config.leads(one="in", two="ground", gate="out")
        ]


class FakeDiode(FakeDca75):
    """A diode of `drop_v` and no resistance, main terminal 2's lead above
    1's."""

    def __init__(self, *, result: bytes, drop_v: float = 0.6) -> None:
        super().__init__(result=result)
        self.drop_v = drop_v
        self.dacs = [0.0, 0.0, 0.0]
        self.drives = b"\0\0\0"

    def reply(self, command: Command, frame: bytes) -> bytes:
        match command:
            case Command.VOLTS:
                volts, channel = struct.unpack_from("<fB", frame, 2)
                self.dacs[channel] = volts
            case Command.ALL_VOLTS:
                self.dacs = list(struct.unpack_from("<3f", frame, 2))
            case Command.LEAD_DRIVES:
                self.drives = frame[2:5]
            case Command.ADCS:
                anode = min(self.dacs[1], self.dacs[0] + self.drop_v)
                at = [0.0, self.dacs[0], anode, 0.0]
                self.volts = [0.0] * 8 + [self.dacs[1], anode]
                self.volts += [at[drive] for drive in self.drives]
            case _:
                pass
        return super().reply(command, frame)
