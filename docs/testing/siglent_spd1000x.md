# siglent_spd1000x

Tried on an SPD1305X (firmware 2.1.1.9R1, hardware V1.0) over VXI-11
(`TCPIP::<host>::INSTR`), nothing connected to its output but a 34461A,
at about 1000 readings a second.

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
- **Turned on at once after a setting, the output can come up at the
  voltage before it.**  6 V stored, 1 V set, 1 A limit, the peak by the
  34461A:

  | From `*OPC?` for the setting to `OUTP CH1,ON` | Peak above 1.05 V |
  |---|---|
  | 0 ms | 3 of 6: 6.00, 1.48, 1.09 V |
  | 10 ms | 1 of 6: 5.75 V |
  | 20 ms | none of 6 |
  | 50 and 100 ms | none of 5 each |

  30 V at 3 A stored, 1 V set and the output turned on at once: 8.8 V 1 s
  later.  `set_limits()` waits 0.2 s.
- With the output on, the voltage changes 0.1 to 0.7 s after the setting,
  and with the output turned on, 0.02 to 0.03 s after.
- The voltage rises as the current limit charges the output: at 0.1 A,
  0.1 V a millisecond, so about 1 mF.  With no load it falls by half in
  0.6 s, the output on or off.
- Measurements follow a change by 0.2 to 0.6 s.  The first after the output
  is turned on is an old one: 1.927 V, set to 2 V, after a run at 3 V.
- `remote-sense on` with the output on and the sense terminals open: the
  supply turned the output off.
- An unknown query is answered at once, empty, over VXI-11, and not at all
  over the socket, where an error's answer ends in two line feeds.

## Not tried

- Anything with a load: constant current, and either protection acting.
- Remote sense with the sense terminals connected.
- `reset` and `voltage-protection` on firmware that has them.
- USB, and an SPD1168X.
