# siglent_ssa3000x

Tried on an SSA3021X Plus (firmware 3.2.2.6.3R16), the identity only.

## Works

- `*IDN?`, over VXI-11 (`TCPIP::<host>::INSTR`) and over the socket on
  port 5025 with a line feed ending each message: four fields, the model
  field `SSA3021X Plus`.

## Not tried

- Everything else: opening by the driver, each setter and getter, each
  verb of the command.  Tested with fakes only.

## To check

Where the programming guide (PG0703P_E02B) is silent, ambiguous or at
odds with the data sheet (DS0703P_E04H) or the user manual
(UG0703P_E02E):

- Opening: whether the device clear changes any setting, and what
  `*ESR?` answers after the flush's read with nothing to say.
- `*OPC?`: whether it holds its answer until a single sweep is done, or
  answers 0 until then, or answers 1 at once (then `take_sweep()` returns
  before the trace is complete); and what it does in continuous sweep,
  where `set_sweep()` asks it.
- `:SYSTem:ERRor?`: not in the guide and never sent; whether the
  analyzer has it, which would say which command was refused.
- Whether a refused command sets a bit of `*ESR?` at all, and whether a
  value out of range is refused or clamped.
- `:TRACe:DATA? 1`: the form of the answer, whether a comma follows the
  last point, and that there are 751 points; how long it takes.
- The number forms sent: `300000000.0 Hz`, `0.0 DBM`, `0.05 s`,
  `10.0 dB`, and an exponent as Python writes it (`1e-05 s`).
- That a value alone uncouples a setting; the driver sends
  `...:AUTO OFF` first.
- The limits: the reference level's range (-100 to 30 dBm in the guide,
  -200 to 30 in the data sheet) and its dependence on the attenuation
  and the preamplifier (user manual, 2.1.3.1); the attenuation (to 51,
  50 or 31 dB); the video bandwidth (to 1 MHz or 3 MHz); the shortest
  sweep time (450 us, 900 us or 1 ms), in zero span too; a start below
  9 kHz.
- The unit of `:CALCulate:MARKer1:Y?`, of the trace and of
  `:DISPlay:WINDow:TRACe:Y:RLEVel?` when `:UNIT:POWer` is not dBm.
- The marker in zero span, where its X is a time.
- The noise marker: whether its reading needs a sweep after
  `:CALCulate:MARKer1:FUNCtion NOISe`, and its value against the
  trace's less 10 log of the resolution bandwidth.
- The keywords the queries answer: `NORMAL` or `NORM` for the detector,
  long or short forms for the rest.
- `*RST`: what it sets, continuous sweep among it, and how long it takes.
- `:SWEep:COUNt` in a single sweep: that `*OPC?` waits for all of them.
