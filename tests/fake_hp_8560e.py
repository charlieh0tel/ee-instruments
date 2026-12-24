"""A fake HP 8560E behind a fake pyvisa resource, for tests."""

from collections import deque

import pyvisa
from fake_scpi import FakeManager, FakeResource
from pyvisa.constants import StatusCode

from ee_instruments.hp_8560e import HP8560E, TERMINATOR

RESOURCE = "TCPIP::gateway::gpib0,18::INSTR"
# ERR 112, "??CMD??", unrecognized command (user's guide, chapter 9).
UNRECOGNIZED = "112"


class Fake8560E(FakeResource):
    """An 8560E: every message ends with the terminator; ERR? answers the
    error codes and clears them, 0 for none; DONE? answers 1; a header in
    `refused` lists an unrecognized command, after those in `persistent`."""

    def __init__(self) -> None:
        super().__init__(idn="HP8560E,002,H03")
        # The resource's timeout, ms, when each DONE? was written.
        self.done_timeouts: list[float] = []
        # Hardware error codes listed at every ERR?.
        self.persistent: list[str] = []
        # Memory by address, and the address ZRDWR? reads next.
        self.memory: dict[int, int] = {}
        self.address = 0
        # The HP-GL a PLOT command makes it talk.
        self.plot = "SP1;PU;PA250,279;PD;PA10250,7479;SP0;"
        # Normalization is off, as after a preset.
        self.answers["NORMLIZE?"] = "0"
        # Whether the trace held is normalized.  As an 8560E did: turning
        # normalization on normalizes it at once; turning it off leaves it
        # until the next sweep.
        self.trace_normalized = False
        # The marker's amplitude after each sweep, in turn.
        self.marker_readings: deque[str] = deque()

    def _write(self, message: str) -> None:
        self.written.append(message)
        assert message.endswith(TERMINATOR)
        command = message.removesuffix(TERMINATOR)
        if command == "DONE?":
            self.done_timeouts.append(self.timeout)
        if command == "NORMLIZE ON":
            self.trace_normalized = True
        elif command == "TS":
            self.trace_normalized = self.answers["NORMLIZE?"] in ("1", "ON")
            if self.marker_readings:
                self.answers["MKA?"] = self.marker_readings.popleft()
        if command in self.silent:
            return
        if command.startswith("PLOT "):
            self.output.append(self.plot)
        elif command.startswith("ZSETADDR "):
            self.address = int(command.split(" ", 1)[1])
        elif set(command.split(TERMINATOR)) == {"ZRDWR?"}:
            # Several in a message, each answered in a message of its own.
            for _ in command.split(TERMINATOR):
                self.output.append(str(self.memory[self.address]))
                self.address += 1
        elif command.endswith("?"):
            self.output.append(self._answer(command))
        elif " " in command:
            header, value = command.split(" ", 1)
            if header in self.refused:
                self.errors.append(UNRECOGNIZED)
            else:
                # A level in dB is answered without its unit.
                self.answers[f"{header}?"] = value.removesuffix("DB")

    def read_stb(self) -> int:
        """Refused, as any operation, after a read that timed out."""
        self._unstall(pyvisa.errors.VisaIOError(StatusCode.error_io))
        return super().read_stb()

    def _answer(self, query: str) -> str:
        if query == "ERR?":
            answer = ",".join([*self.persistent, *self.errors]) or "0"
            self.errors.clear()
            return answer
        if query == "DONE?":
            return "1"
        if query == "ID?":
            return self.idn
        return self.answers[query]


def analyzer(*persistent: str) -> tuple[HP8560E, Fake8560E]:
    """An analyzer opened, `persistent` its hardware errors then."""
    resource = Fake8560E()
    resource.persistent = list(persistent)
    return HP8560E(FakeManager(resource), RESOURCE).open(), resource
