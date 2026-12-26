# hp_e4418b_flash

Not tried on a meter.  `check` of Keysight's `E4418-A1-09-01.dload` finds two
records, 0x020000 to 0x0E916F and 0x0E9170 to 0x0F462B, with the length and
the sums right (SHA-256
52e9b201a5056aa09f7e0f26870a783f69245d1cdba735acdd54f16b8b8325d5).

What the meter does with a download is from the code of its boot ROM and of
firmware A1.09.01, and Keysight's sequence from its updater, Dload 2.1.  The
meter on the bench has the boot ROM read, A.02.00 (`hp_e4418b version`).

## To check

- That an E5810A holds a write for the length of the erase: its I/O timeout
  is asked for as 180 s.
- That END with the file's last byte, and no newline after it, does no harm.
- `flash`, and the time it takes; then, the meter turned off and on:
  - `hp_e4418b version` answers A1.09.01, and the options and the board
    versions as before; `identify` the serial number.
  - `*TST?` passes.
  - The tables are written back, those renamed too, and every table is as in
    the backup.
  - Whether the service data was kept, or `flash` wrote any of it back.
  - Zero and calibrate, and a reading of POWER REF.
- `recover`: with the top softkey held at power-on, the meter listens at
  address 13.
