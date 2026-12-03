"""A fake Keysight scope that models an acquisition, for tests: armed until
stopped or finished, then working on its segments with the remote interface
disabled."""

from fake_scpi import FakeResource, like_a_scope

# :OPERegister:CONDition? bits: running, and the remote interface enabled.
RUN = 1 << 3
REMOTE = 1 << 4
SETTINGS_CONFLICT = '-221,"Settings conflict"'
# The queries answered whatever the scope is doing: its status model.
STATUS_QUERIES = (":TER?", ":OPERegister:CONDition?")


class FakeScope(FakeResource):
    """A FakeResource answering as a scope (like_a_scope) whose state
    follows :SINGle, :RUN and :STOP.

    While armed, `*OPC?` gets no answer.  While the remote interface is
    disabled, a command queues -221 and is not taken, and any query but the
    status model's gets no answer.  The interface is disabled for
    `disabled_polls` readings of the condition register; stopping an armed
    acquisition that has triggered disables it for `work_polls` readings.
    """

    def __init__(self, work_polls: int = 0) -> None:
        super().__init__(echo=like_a_scope)
        # A single or run is in progress.
        self.armed = False
        # The trigger event latch, which :TER? reads and clears.
        self.triggered = False
        # The acquisition in progress has acquired a segment.
        self.acquired = False
        # Readings of the condition register left with the interface
        # disabled.
        self.disabled_polls = 0
        self.work_polls = work_polls
        # A trigger comes as soon as the scope is armed, and no other.
        self.triggers_once = False

    def trigger(self) -> None:
        """A trigger comes: a segment of several is acquired."""
        self.triggered = True
        self.acquired = True

    def finish(self) -> None:
        """The last trigger comes: the scope stops and works on what it
        acquired."""
        self.triggered = True
        self.acquired = True
        self.armed = False
        self.disabled_polls = self.work_polls

    def _condition(self) -> int:
        enabled = self.disabled_polls == 0
        self.disabled_polls = max(self.disabled_polls - 1, 0)
        return (RUN if self.armed else 0) | (REMOTE if enabled else 0)

    def _write(self, message: str) -> None:
        query = message.split(" ", 1)[0].endswith("?")
        if message in self.silent:
            super()._write(message)
        elif message == ":OPERegister:CONDition?":
            self.written.append(message)
            self.output.append(f"+{self._condition()}")
        elif message == ":TER?":
            self.written.append(message)
            self.output.append(f"+{int(self.triggered)}")
            self.triggered = False
        elif self.disabled_polls:
            self.written.append(message)
            if not query:
                self.errors.append(SETTINGS_CONFLICT)
        elif message == "*OPC?" and self.armed:
            self.written.append(message)
        else:
            if message in (":SING", ":RUN"):
                self.armed = True
                self.triggered = self.acquired = self.triggers_once
            elif message == ":STOP":
                if self.armed and self.acquired:
                    self.disabled_polls = self.work_polls
                self.armed = False
            super()._write(message)
