"""A DCA75 as peak_dca75.Transport has it: its frames, no part's physics."""

import struct

from ee_instruments.peak_dca75 import Command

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
