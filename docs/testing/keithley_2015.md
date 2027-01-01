# keithley_2015

Tried on a 2015 (firmware B15).

## Works

- `terminals()`, autozero and trigger delays.
- Several readings by `READ?` and by `INIT` and `FETCh?`, with bus and
  external trigger sources.
- Each frequency and period aperture.
- `configure_distortion()` with a set fundamental and with one acquired
  before every reading, and each cutoff.
- The commands `identify`, `errors`, `reset`, `preset`, `configure
  dc_volts`, `read`, `status` in DC volts and in distortion, `distortion` and
  `fundamental`.
- `distortion` and `read`, of 1 kHz with 5 kHz at 10 % from a 33512B:

  | measured | set | read |
  | --- | --- | --- |
  | `thd --highest-harmonic 5` | -20.00 dB | -20.00 dB |
  | the same, `--unit percent` | 10 % | 9.999 % |
  | `thd_n` | -20.00 dB | -20.00 dB |
  | `thd_n --unit percent` | 10 % | 9.998 % |
  | `sinad` | 20.04 dB | 20.04 dB |
  | `sinad`, cutoffs 100 Hz and 4 kHz | | 79.9 dB |
  | `thd`, `--shaping a_weighting` | | -19.53 dB |
  | `c_message`, `ccitt` | | -48.50, -56.99 dB |
  | `ccir`, `ccir_arm` | | -8.30, -8.30 dB |

- `fundamental acquire` and `distortion` after a `reset`, after the frequency
  is moved, and with no signal (`no fundamental found`); `auto`, the signal
  moved from 1 kHz to 700 Hz.
- An overload, +0.5 and -0.5 V on the 100 mV range: none, no error queued.

## Worth knowing

- SINAD is (S+N+D)/(N+D), the radio one (the manual, "Measuring distortion").
- `:SENS:DIST:FREQ:ACQ` measures on the range the meter has, and only a
  reading auto ranges it: after a `reset` it is on the 1000 V range and finds
  nothing.  It then leaves the frequency as it was, with no error queued.
  The driver takes a reading first, and raises if nothing is found.
- At 7 mV rms the acquisition gives 20 Hz, its least, which the driver takes
  for nothing found; at 35 mV it works.  `--fundamental HZ` needs none.
- In another function the acquisition queues -200; a frequency or `auto` is
  taken there.
- SINAD of a second tone at 1.5 times the fundamental, 10 %: 18.9 dB, 0.7 dB
  standard deviation, for 20.04; at 2, 3 and 5 times, within 0.02 dB.
- A trigger delay reads back to 1 ms.
- A range of 3 V takes the 10 V range with no error; 2000 V is refused
  (-222), as is a fundamental of 1 MHz.

## Not tried

- What the verb `preset` leaves in the distortion function.
