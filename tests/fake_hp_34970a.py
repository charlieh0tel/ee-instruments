"""A fake HP 34970A."""

import re

from fake_scpi import FakeResource

IDN = "HEWLETT-PACKARD,34970A,0,13-2-2"
# What the fake answers for an empty slot: made up, as the User's Guide does
# not give it.
EMPTY = "EMPTY"
INTERRUPTED = '-410,"Query INTERRUPTED"'
# The answers after a reset, with the internal DMM.
SETTINGS = {
    "INST:DMM:INST?": "1",
    "INST:DMM?": "1",
    "ROUT:SCAN?": "#13(@)",
    "TRIG:SOUR?": "IMM",
    "TRIG:TIM?": "+1.00000000E+01",
    "TRIG:COUN?": "+1.00000000E+00",
    "ROUT:MON:STAT?": "0",
    "DATA:POIN?": "+0",
    "STAT:OPER:COND?": "+0",
    "STAT:QUES:COND?": "+0",
    "STAT:ALAR:COND?": "+0",
    "CAL:COUN?": "+42",
    "CAL:STR?": '"CAL: 06-01-98"',
    "CAL:SEC:STAT?": "1",
    "DIAG:DMM:CYCL?": "+11,+12,+13",
}
CYCLES = re.compile(r"DIAG:REL:CYCL\? \(@([\d,]+)\)")


class FakeHP34970A(FakeResource):
    """Its `modules` are models by slot; a slot left out is EMPTY.  A relay's
    cycle count is its own number.  A query sent with an answer unread queues
    INTERRUPTED, and the answer unread stays (User's Guide, p. 308)."""

    def __init__(self, modules: dict[int, str] | None = None) -> None:
        super().__init__(idn=IDN)
        self.answers.update(SETTINGS)
        for slot in (100, 200, 300):
            model = (modules or {}).get(slot)
            self.answers[f"SYST:CTYP? {slot}"] = (
                EMPTY if model is None else f"HEWLETT-PACKARD,{model},0,1.0"
            )

    def _write(self, message: str) -> None:
        if self.output and "?" in message:
            self.written.append(message)
            self.errors.append(INTERRUPTED)
            return
        super()._write(message)

    def _answer(self, query: str) -> str:
        if (cycles := CYCLES.fullmatch(query)) is not None:
            return ",".join(f"+{relay}" for relay in cycles[1].split(","))
        return super()._answer(query)
