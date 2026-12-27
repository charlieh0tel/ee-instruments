# siglent_spd1000x

Tried on an SPD1305X (firmware 2.1.1.9R1, hardware V1.0) over VXI-11
(`TCPIP::<host>::INSTR`), nothing connected to its output.

## Works

- Opening changes neither the output nor a setting.
- `identify`, `errors`, `query`, `send` and `clear`.
- `set`, output on and off: set to 3.3 V it measured 3.298 V, to 12 V
  12.002 V, 1 s after.
- `output on` and `off`, `measure` and `status`.
- `remote-sense on` and `off`, the output off.
- `current-protection`, at 5 A and 5.5 A, read back.
- A voltage of 30.1 V is refused, nothing sent.

## Worth knowing

- `CH1:VOLT 30.001`, `31` and `-1`, `CH1:CURR 5.5` and `OCP 5.501` are
  ignored: the setting stays and no error is queued.  `CH1:CURR 5.001` is
  taken.
- `*RST`, `OVP`, `OVP?` and `OUTP:RESE:PROT` queue -113, "Undefined
  header"; `reset` and `voltage-protection` fail with it.  Siglent's
  revision history has `OVP` from 2.1.2.12R2 and `*RST` from 2.1.2.12R3,
  and says 2.1.1.x cannot be upgraded to them: the processor is another.
- `*OPC?`, `*CLS`, `*ESR?` and `*TST?` are taken, though the manual lists
  none.  `*OPC?` answers before the output has changed.
- Measurements follow a change by 0.2 to 0.6 s.  The first after the output
  is turned on is an old one: 1.927 V, set to 2 V, after a run at 3 V, and
  30.000 V, set to 1 V, once.
- Set from 30 V to 0 V with no load, the output was at 6 V after 2 s.
- `remote-sense on` with the output on and the sense terminals open: the
  supply turned the output off.
- An unknown query is answered at once, empty, over VXI-11, and not at all
  over the socket, where an error's answer ends in two line feeds.

## Not tried

- Anything with a load: constant current, and either protection acting.
- Remote sense with the sense terminals connected.
- The output's voltage by another meter, as it is turned on and set.
- `reset` and `voltage-protection` on firmware that has them.
- USB, and an SPD1168X.
