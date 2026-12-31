"""The 8753D's EEPROM backup disk against the dump of its EEPROM by HP-IB."""

from ee_instruments.checkout import CAL_BACKUPS

BACKUP = CAL_BACKUPS / "8753D_SN3410A08494_20261230"
# The option mask, the serial number and byte 13, which the disk has as 0.
LEFT_OUT = 14


def test_the_disk_has_the_eeproms_bytes() -> None:
    disk = BACKUP.with_name(f"{BACKUP.name}_floppy_N08494.e").read_bytes()
    dump = BACKUP.with_name(f"{BACKUP.name}_eeprom.bin").read_bytes()
    high, low = disk[0::2], disk[1::2]
    assert low[LEFT_OUT:] == dump[LEFT_OUT:]
    assert set(high[LEFT_OUT:]) == {0x51}
    assert not any(disk[: 2 * LEFT_OUT])
