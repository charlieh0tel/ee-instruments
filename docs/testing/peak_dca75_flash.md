# peak_dca75_flash

The command has been tried on a fake only.  The sequence it sends was tried on
a DCA75 (serial 097139, hardware 0001) on USB, by a script: firmware 0014 to
0029, from Peak's `DCAPro0029.hex` (SHA-256
`d557ffe24b63826b1e27deed361a61a065461af73fa7943379ae9e6b8f0f5004`).

## Works

- The file is read, whole: 125952 bytes from 0x1000.
- By the script: the bootloader on the bus 1.6 s after the command for it,
  the erase in 4.1 s, 2172 packets in 9.9 s, and the unit back 5.5 s after
  the restart: 26 s in all.  Its calibration constants were as before.

## Worth knowing

- The bootloader answers a query with
  `51 3a 01 01 00 10 00 00 00 ec 01 00 ff`: 58 bytes of data a packet, one
  byte an address, and one region, of type 1, 0x1EC00 bytes from 0x1000.
- It is `Peak Atlas Bootloader`, 04d8:003c, with the unit's serial number.

## Not tried

- The command on a unit: from its firmware, and from its bootloader after an
  interrupted write.
- A bootloader of another memory map; two units connected.
