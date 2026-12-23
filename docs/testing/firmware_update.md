# firmware_update

Tried on a 33512B, by socket (`::5025::SOCKET`): `Agt335xx_rev_05_03.upd`
updated it from 3.03-1.19-2.00-52-00 to 5.03-1.19-2.00-58-00.

`--usb`, on the same 33512B at 5.03: its front-panel update found
`335xx/build.xml` and `335xx/Nk.bin` on the drive and asked whether to
install firmware the same as or older than its own.  Answered no.

## Worth knowing

- `DIAG:UPD:DIR?` answered `\Agilent Flash\User\`, so the files went by
  `MMEM:DOWN` to `INT:\`; `DIAG:UPD:FSPace?` answered 52101120 bytes.
- The image is 21324462 bytes; the update took under two minutes, and the
  generator answered `*IDN?` again 20 to 40 s after it restarted.
- Sending the whole `.upd` file after `SYSTem:UPDate` changed nothing:
  the generator took the bytes and queued no error.

## To check

- `--usb`: the front-panel update carried through, from a drive holding
  firmware newer than the instrument's.
- `--usb` on the other families: `336xxA`, `DAQ970A`, `34461A`, the
  53200A counters.  The layout is from the utility's code
  (Keysight.FirmwareUpdate.dll 1.0.31), not a drive it prepared.
- The FTP path, for an instrument whose `DIAG:UPD:DIR?` names a
  temporary directory.
