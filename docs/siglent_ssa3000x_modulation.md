# Transmitter tests with an SSA3000X Plus's modulation analyzer

Commands follow `uv run siglent_ssa3000x`.

    mode modulation
    modulation-measure fm --center 146.52M --ifbw 60k --low-pass 3k
    modulation-sinad fm --center 146.52M --ifbw 60k --low-pass 3k
    mode spectrum

- **Input**: 33 dBm is the absolute maximum, 20 dBm the most the mode takes
  (-30 the least).  Put a power attenuator of 30 dB or more at a transmitter.
- **IFBW**: over 2 (deviation + rate) for FM, 2 x rate for AM.
- **Low-pass**: the IFBW over 6, 20, 60, 200, 600 or 2000.  It hides whatever
  is above it: for harmonics, 3 x rate at least.  It sets the capture's length,
  19.58 ms at 3 kHz; the default, 200 kHz, is too short for 1 kHz.
- **Offset**: the size is right, the sign is not reliable, so it is not
  printed.  Move `--center` a known amount to tell the direction.
- **Modes**: two changes with no pause between crash the analyzer until its
  power is removed.  `mode` waits 1 s; after `send ":INSTrument ..."`, wait.

## SINAD

`modulation-sinad` gives the radio SINAD, (S+N+D)/(N+D) in power, as in the 12
dB sensitivity test; the converters' S/(N+D) is 10 log(10^(SINAD/10) - 1).
It fits the tone to the demodulated waveform by least squares; the rest is N+D,
the powers averaged over `--captures`.  `--tone` if the rate measured is wrong.

Only 300 Hz to the low-pass counts, so CTCSS (PL), DCS and hum do not;
`--high-pass off|HZ` changes that.  Of FM, the CTCSS tone's frequency and
deviation are printed, from one more capture.  The `deviation` is the peak of
all, CTCSS too: the one to hold to 5 or 2.5 kHz.  There is no de-emphasis.

At 146 MHz with 3 kHz of deviation and at 927 MHz with 1.5 kHz, 2 kHz at 10 %,
20.04 dB, read 20.0 dB with CTCSS at a sixth of the tone and without; the limit
there was 56 and 51 dB.  Deviation from 1.5 to 5 kHz read 0.1 to 0.3 % low.

The screen's "SINAD" is not SINAD: it is 2 x 20 log(tone/harmonics), and all
but ignores noise and other tones.

FM at 1 kHz, IFBW 60 kHz, low-pass 3 kHz, before the high-pass and the
correction of the waveform's droop, in dB:

| added | set | computed | screen |
| --- | --- | --- | --- |
| nothing | | 41.0 (images above the low-pass) | 70.0 |
| 2 kHz, 25 % | 12.3 | 12.7 | 23.8 |
| 2 kHz, 50 % | 7.0 | 7.3 (7.1 with a low-pass of 10 kHz) | 12.0 to 12.4 |
| 1.5 kHz, 10 % | 20.0 | 20.2 | 69.4 |
| noise | 18.3 | 18.5 | 64.5 to 67.6 |

A Keithley 2015's SINAD of the audio sent, at the same time, agreed within
0.5 dB for tones at harmonics and 0.8 dB for noise, from 7 to 30 dB; with the
correction, 0.02 dB at 20 dB for 2 kHz and 0.5 for noise
(docs/testing/siglent_ssa3000x.md).
