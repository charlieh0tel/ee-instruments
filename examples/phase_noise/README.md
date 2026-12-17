# Phase noise example: a tinyGTC's 100 MHz output

Measured on the HP 8560E, serial number 3517A01898, firmware 971024,
2026-12-16, by commands before the files carried a revision.

- `gtc.json`: `measure-phase-noise`, the tinyGTC's output, +8.3 dBm,
  cabled straight to the input; 20 dB of attenuation, 100 Hz to 1 MHz:

  ```
  uv run hp_8560e measure-phase-noise gtc.json --carrier 100M \
      --label "tinyGTC 100 MHz output" --integrate 1k 100k \
      --danl ../../noise_floors/8560E_SN3517A01898_20261214_danl.json
  ```

- `gtc_floor.json`: `measure-floor` of that run, the input terminated
  (50 ohms) and nothing else cabled:

  ```
  uv run hp_8560e measure-floor gtc.json gtc_floor.json
  ```

- `gtc.png`: the run against its floor:

  ```
  uv run hp_8560e plot-phase-noise gtc.json gtc.png \
      --danl ../../noise_floors/8560E_SN3517A01898_20261214_danl.json \
      --floor gtc_floor.json
  ```

What it shows, in dBc/Hz:

- Above about 30 kHz, the tinyGTC's own noise, 10 to 15 dB above the
  analyzer's specified noise sidebands: a peak of about -100 at 50 to
  70 kHz, falling to -119 at 1 MHz.
- Below 30 kHz, 49 of the 80 points flagged: within 10 dB of the
  specified noise sidebands, or below them, so of the tinyGTC and the
  analyzer's own sidebands together, an upper bound on each.  From 100 Hz
  to 1 kHz the readings, -94 to -104, are below the specified sidebands.
- The floor, the analyzer's broadband noise, -126 to -137, 20 to 35 dB
  below every reading, and within about 1 dB of the DANL survey's at the
  run's level at the mixer.
- From 1 to 100 kHz: noise/carrier -52.0 dB, phase jitter 3.57 mrad rms,
  time jitter 5.68 ps rms, residual FM 229 Hz rms.
