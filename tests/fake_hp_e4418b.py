"""A fake HP E4418B behind a fake pyvisa resource: its settings, readings
in turn, and its tables."""

import numpy as np
from fake_scpi import UNDEFINED_HEADER, FakeResource, like_a_counter

from ee_instruments.hp_e4418b import PEEK_QUERY, RAM_ADDRESS, RAM_BYTES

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
    "SENS1:CORR:CSET1:SEL?": '""',
    "SENS1:CORR:CSET1:STAT?": "0",
    "SENS1:CORR:CSET2:SEL?": '""',
    "SENS1:CORR:CSET2:STAT?": "0",
    "SENS1:CORR:GAIN4?": "+1.00000000E+002",
    "SENS1:CORR:GAIN2?": "+0.00000000E+000",
    "SENS1:CORR:GAIN2:STAT?": "0",
    "SENS1:CORR:DCYC?": "+1.00000000E+000",
    "SENS1:CORR:DCYC:STAT?": "0",
    "CALC1:GAIN?": "+0.00000000E+000",
    "CALC1:GAIN:STAT?": "0",
    "CALC1:REL:STAT?": "0",
    **{
        f"{node}:LIM:{query}": answer
        for node in ("SENS1", "CALC1")
        for query, answer in {
            "LOW?": "-9.00000000E+001",
            "UPP?": "+9.00000000E+001",
            "STAT?": "0",
            "CLE:AUTO?": "1",
            "FCO?": "+0",
        }.items()
    },
    "STAT:DEV:COND?": "+2",
    "STAT:QUES:POW:COND?": "+0",
    "STAT:QUES:CAL:COND?": "+0",
    "SERV:SNUM?": "0",
    "SERV:OPT?": '""',
    "SERV:VERS:PROC?": '"C"',
    "SERV:VERS:SYST?": '"2"',
    "DIAG:VERS:BOOT?": '"A.02.00"',
    "DIAG:VERS:FW?": '"May 12 2009" "10:15:44"',
    # a0111a0103, as an A1.07.00 meter answers.
    "DIAG:DSP? 14343": "+24880",
    "DIAG:DSP? 14344": "+12593",
    "DIAG:DSP? 14345": "+12641",
    "DIAG:DSP? 14346": "+12337",
    "DIAG:DSP? 14347": "+12339",
}

# The commands to its tables.
TABLE_COMMANDS = {
    "MEM:TABL:SEL",
    "MEM:TABL:FREQ",
    "MEM:TABL:GAIN",
    "MEM:TABL:MOVE",
    "MEM:CLE:TABL",
    "MEM:CLE",
    "SENS1:CORR:CSET1:SEL",
    "SENS1:CORR:CSET1:STAT",
    "SENS1:CORR:CSET2:SEL",
    "SENS1:CORR:CSET2:STAT",
}
SENSOR_SELECT = "SENS1:CORR:CSET1:SEL"
SENSOR_ON = "SENS1:CORR:CSET1:STAT"
NOT_FOUND = '-256,"File name not found"'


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
        # Each table's frequencies and factors, as text; the one chosen to
        # be read and written.
        self.tables: dict[str, tuple[list[str], list[str]]] = {
            "DEFAULT": ([], ["100"]),
            "HP8482A": (["100000", "4200000000"], ["98", "97.6", "87"]),
            "CUSTOM_0": ([], []),
            "CUSTOM_A": ([], []),
            "OFFSETS": (["1000000"], ["99"]),
        }
        # Those that are offset tables.
        self.offset_tables = {"CUSTOM_A", "OFFSETS"}
        self.edited = ""
        self.fails: dict[str, str] = {}
        # Queries it refuses: an error, and no answer.
        self.unsupported: set[str] = set()
        # What DIAG:PEEK:BLOCK? answers from, by address from RAM_ADDRESS,
        # and what ends each answer.
        self.ram = bytes(index * 7 % 251 for index in range(RAM_BYTES))
        self.peek_end = b"\n"

    def _table_command(self, header: str, value: str) -> str | None:
        """Do a command to the tables; the error it queues, if any."""
        names = [name.strip('"') for name in value.split(",")]
        if header == "MEM:TABL:SEL":
            if names[0] not in self.tables:
                return NOT_FOUND
            self.edited = names[0]
        elif header == "MEM:TABL:MOVE":
            old, new = names
            if old not in self.tables:
                return NOT_FOUND
            if new in self.tables:
                return '-257,"File name error"'
            self.tables[new] = self.tables.pop(old)
        elif header.endswith(":SEL"):
            is_sensor = header == SENSOR_SELECT
            name = names[0]
            if name not in self.tables or (name in self.offset_tables) == is_sensor:
                return NOT_FOUND
            frequencies, factors = self.tables[name]
            if (is_sensor and not factors) or len(factors) != len(
                frequencies
            ) + is_sensor:
                return '-226,"Lists not same length"'
            self.answers[f"{header}?"] = value
        elif header.endswith(":STAT"):
            selected = self.answers[header.replace("STAT", "SEL?")]
            if value == "ON" and selected == '""':
                return '-221,"Settings conflict"'
            self.answers[f"{header}?"] = str(int(value == "ON"))
            if header == SENSOR_ON:
                self._use_sensor_table(on=value == "ON", name=selected.strip('"'))
        elif header == "MEM:CLE":
            self.tables[names[0]] = [], []
        else:
            frequencies, factors = self.tables[self.edited]
            if header == "MEM:TABL:FREQ":
                frequencies = value.split(",")
            elif header == "MEM:TABL:GAIN":
                factors = value.split(",")
            else:
                frequencies, factors = [], []
            self.tables[self.edited] = frequencies, factors
        return None

    def _use_sensor_table(self, *, on: bool, name: str) -> None:
        """Turning a table on sets both cal factors to the table's, and off
        the reference cal factor alone to 100%."""
        if not on:
            self.answers["CAL1:RCF?"] = "+1.00000000E+002"
            return
        frequencies, (reference, *factors) = self.tables[name]
        self.answers["CAL1:RCF?"] = reference
        if factors:
            # Linear between the points, to the meter's 0.1%.
            factor = np.interp(
                float(self.answers["SENS1:FREQ?"]),
                [float(hz) for hz in frequencies],
                [float(percent) for percent in factors],
            )
            self.answers["SENS1:CORR:CFAC?"] = f"{factor:.1f}"

    def _table_answer(self, query: str) -> str:
        if query == "MEM:CAT:TABL?":
            entries = (
                f'"{name},TABL,{8 + 6 * len(frequencies)}"'
                for name, (frequencies, _) in self.tables.items()
            )
            return ",".join(["1178", "10040", *entries])
        frequencies, factors = self.tables[self.edited]
        values = frequencies if query.startswith("MEM:TABL:FREQ") else factors
        if query.endswith(":POIN?"):
            return f"+{len(values)}"
        return ",".join(f"{float(value):+.8E}" for value in values)

    def _write(self, message: str) -> None:
        header, _, value = message.partition(" ")
        if header in TABLE_COMMANDS and header not in self.refused:
            self.written.append(message)
            if error := self._table_command(header, value):
                self.errors.append(error)
            return
        if message in self.unsupported:
            self.written.append(message)
            self.errors.append(UNDEFINED_HEADER)
            return
        if header == PEEK_QUERY:
            self.written.append(message)
            address, words = map(int, value.split(","))
            start = address - RAM_ADDRESS
            self.raw += self.ram[start : start + 2 * words] + self.peek_end
            return
        free_running = self.answers["INIT1:CONT?"] == "1"
        if message in ("READ1?", "*OPC?") and free_running:
            self.written.append(message)
            if message == "READ1?":
                self.errors.append('-213,"INIT ignored"')
            return
        super()._write(message)
        if header == "SENS1:CORR:GAIN2":
            self.answers["SENS1:CORR:GAIN2:STAT?"] = "1"
        if header == "SENS1:CORR:DCYC":
            self.answers["SENS1:CORR:DCYC:STAT?"] = "1"
        if message in self.fails:
            self.errors.append(self.fails[message])

    def _answer(self, query: str) -> str:
        if query.startswith("MEM:"):
            return self._table_answer(query)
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
