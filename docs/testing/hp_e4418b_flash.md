# hp_e4418b_flash

An E4418B with boot ROM A.02.00, at GPIB address 13 behind an E5810A, taken
from firmware A1.07.00 to A1.09.01 on 2026-12-26 with Keysight's
`E4418-A1-09-01.dload` (SHA-256
52e9b201a5056aa09f7e0f26870a783f69245d1cdba735acdd54f16b8b8325d5).

What the meter does with a download is from the code of its boot ROM and of
firmware A1.09.01, and Keysight's sequence from its updater, Dload 2.1.

## Works

- `check`: two records, 0x020000 to 0x0E916F and 0x0E9170 to 0x0F462B, the
  length and the sums right.
- `flash`: 3 min from the end of the backup to the start of the restore, the
  meter turned off and on between.  The E5810A holds the write through the
  erase; END with the file's last byte, and no newline after it, is taken.
- After it, and the meter turned off and on again:
  - `hp_e4418b version`: A1.09.01, built May 12 2009 10:15:44; the DSP, the
    gate array, the boot ROM, the options and the board versions as before.
  - The service data and all 30 tables, those renamed and those empty too,
    as in the backup.
  - `*TST?` answers +0, and no error is queued.
  - An 8482A on POWER REF, its table on: zero, calibrate, then POWER REF read
    as -0.009 dBm; the table has 98.2% at 50 MHz and a reference cal factor
    of 98%.

## Not tried

- `recover`: that with the top softkey held at power-on the meter listens at
  address 13.
- `restore` by itself, and service data that was lost.
- `--force-run-on-old-bootloader`.
