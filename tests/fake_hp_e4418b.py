"""A fake HP E4418B behind a fake pyvisa resource: its settings, and
readings in turn."""

from fake_scpi import FakeResource, like_a_counter

IDN = "HEWLETT-PACKARD,E4418B,0,A1.07.00"
# After a preset, with a sensor and no table on.
PRESET = {
    "UNIT1:POW?": "DBM",
    "SENS1:FREQ?": "+5.00000000E+007",
    "SENS1:CORR:CFAC?": "+1.00000000E+002",
    "CAL1:RCF?": "+1.00000000E+002",
    "OUTP:ROSC?": "0",
    "SENS1:AVER?": "1",
    "SENS1:AVER:COUN?": "4",
    "SENS1:AVER:COUN:AUTO?": "1",
    "DISP:WIND1:RES?": "3",
    "INIT1:CONT?": "1",
    "SENS1:CORR:CSET1:STAT?": "0",
    "SENS1:CORR:CSET2:STAT?": "0",
    "SENS1:CORR:GAIN2:STAT?": "0",
    "SENS1:CORR:DCYC:STAT?": "0",
    "CALC1:GAIN:STAT?": "0",
    "STAT:DEV:COND?": "+2",
    "STAT:QUES:POW:COND?": "+0",
    "STAT:QUES:CAL:COND?": "+0",
}


def like_an_e4418b(header: str, value: str) -> str:
    """How it answers a setting: numbers in scientific form, ON and OFF as
    1 and 0."""
    return "1" if value == "ON" else like_a_counter(header, value)


class FakeE4418B(FakeResource):
    """An E4418B.  READ1? and FETC1? take the next of `readings`: an answer,
    or an error queued with the answer after it.  READ1? in free run is
    refused with no answer, and *OPC? there is not answered, as the guide
    has them."""

    def __init__(self, *readings: str | tuple[str, str]) -> None:
        super().__init__(idn=IDN, echo=like_an_e4418b)
        self.answers.update(PRESET)
        self.readings = list(readings)
        # The front panel returned to, and what the zero and the
        # calibration queue.
        self.locals = 0
        self.fails: dict[str, str] = {}

    def _write(self, message: str) -> None:
        free_running = self.answers["INIT1:CONT?"] == "1"
        if message in ("READ1?", "*OPC?") and free_running:
            self.written.append(message)
            if message == "READ1?":
                self.errors.append('-213,"INIT ignored"')
            return
        super()._write(message)
        if message in self.fails:
            self.errors.append(self.fails[message])

    def _answer(self, query: str) -> str:
        if query in ("READ1?", "FETC1?"):
            reading = self.readings.pop(0)
            if isinstance(reading, tuple):
                error, reading = reading
                self.errors.append(error)
            return reading
        return super()._answer(query)

    def local(self) -> None:
        self.locals += 1
        self.answers["INIT1:CONT?"] = "1"
