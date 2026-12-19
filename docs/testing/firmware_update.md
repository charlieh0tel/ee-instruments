# firmware_update

Tried on a 33512B, by socket (`::5025::SOCKET`): `Agt335xx_rev_05_03.upd`
updated it from 3.03-1.19-2.00-52-00 to 5.03-1.19-2.00-58-00.

## Worth knowing

- `DIAG:UPD:DIR?` answered `\Agilent Flash\User\`, so the files went by
  `MMEM:DOWN` to `INT:\`; `DIAG:UPD:FSPace?` answered 52101120 bytes.
- The image is 21324462 bytes; the update took under two minutes, and the
  generator answered `*IDN?` again 20 to 40 s after it restarted.
- Sending the whole `.upd` file after `SYSTem:UPDate` changed nothing:
  the generator took the bytes and queued no error.

## To check

- The FTP path, for an instrument whose `DIAG:UPD:DIR?` names a
  temporary directory.
