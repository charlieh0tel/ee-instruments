import dataclasses
import datetime
import math
import sys
import time

import pandas as pd
import pyvisa

from ee_instruments import hp_436a, hp_8662a, rs_smb100a

DEFAULT_RS_SMB100A_SIG_GEN_RESOURCE = "TCPIP::rssmb100a180609.local::INSTR"
DEFAULT_HP_8663A_SIG_GEN_RESOURCE = "TCPIP::e5810a::gpib0,25::INSTR"
DEFAULT_POWER_METER_RESOURCE = "TCPIP::e5810a::gpib0,13::INSTR"
PERCENT = 100.0
# The 436A's POWER REF output: 1 mW at 50 MHz.
POWER_REF_DBM = 0.0
# A POWER REF reading further than this from the expected one is warned about.
REFERENCE_TOLERANCE_DB = 0.05
# An 11708A's attenuation is 30 +/- 0.05 dB at 50 MHz, whichever sensor it
# came with (8480 Series Operating and Service Manual, table 1-2).
PAD_TOLERANCE_DB = 0.05


@dataclasses.dataclass
class SensorInfo:
    model: str
    serial: str
    min_dBm: float
    max_dBm: float
    cal_points: list[tuple[float, float, float]]  # Hz, CF%, Rho
    # The label's REF CF, the cal factor at 50 MHz; None if not known.
    ref_cf_percent: float | None = None
    # Attenuation between POWER REF and the sensor (an 11708A is 30 dB).
    reference_pad_dB: float = 0.0


def corrected_dBm(measured_dBm: float, cf_percent: float) -> float:
    """A reading taken at a 100% cal factor, corrected for a sensor that
    delivers `cf_percent` of the incident power: a ratio of powers, so an
    offset in dB."""
    return measured_dBm - 10 * math.log10(cf_percent / PERCENT)


def expected_reference_dBm(sensor_info: SensorInfo) -> float | None:
    """What the meter reads on POWER REF, with its cal factor at 100%, after
    CAL ADJ was set with the dial at the label's REF CF; None if the REF CF
    is not known."""
    if sensor_info.ref_cf_percent is None:
        return None
    return (
        POWER_REF_DBM
        - sensor_info.reference_pad_dB
        + 10 * math.log10(sensor_info.ref_cf_percent / PERCENT)
    )


def reference_tolerance_dB(sensor_info: SensorInfo) -> float:
    """How far the POWER REF reading may be from the expected one."""
    if sensor_info.reference_pad_dB:
        return REFERENCE_TOLERANCE_DB + PAD_TOLERANCE_DB
    return REFERENCE_TOLERANCE_DB


def reference_warning(
    reading_dBm: float, expected_dBm: float | None, tolerance_dB: float
) -> str | None:
    """Why the POWER REF reading suggests CAL ADJ is off, or None."""
    if expected_dBm is None:
        return "REF CF not known; POWER REF reading recorded but not checked"
    if abs(reading_dBm - expected_dBm) > tolerance_dB:
        return (
            f"POWER REF read {reading_dBm:.2f} dBm, expected {expected_dBm:.2f} dBm:"
            " check CAL ADJ"
        )
    return None


def read_reference(pm, sensor_info: SensorInfo) -> float:
    """Read POWER REF once, to record how CAL ADJ was left."""
    pad = (
        f" through the {sensor_info.reference_pad_dB:g} dB pad"
        if sensor_info.reference_pad_dB
        else ""
    )
    input(f"Sensor on POWER REF{pad}, POWER REF off; press Enter to zero.")
    pm.zero_meter()
    input("POWER REF on; press Enter to read it.")
    reading_dBm = pm.read_with_settling_dBm()
    expected_dBm = expected_reference_dBm(sensor_info)
    expected = "unknown" if expected_dBm is None else f"{expected_dBm:.2f} dBm"
    print(f"POWER REF: {reading_dBm:.2f} dBm, expected {expected}")
    tolerance_dB = reference_tolerance_dB(sensor_info)
    if warning := reference_warning(reading_dBm, expected_dBm, tolerance_dB):
        print(f"warning: {warning}", file=sys.stderr)
    input("POWER REF off, sensor on the generator; press Enter to measure.")
    return reading_dBm


def run(argv, sensor_info, power_levels_dBm):
    rm = pyvisa.ResourceManager("@py")

    # TODO: a better way than this
    if len(argv) >= 2 and "rs" in argv[1]:
        siggy = rs_smb100a.RhodeSchwarzSMB100A(rm, DEFAULT_RS_SMB100A_SIG_GEN_RESOURCE)
        siggy_name = "rssmb100a"
    else:
        siggy = hp_8662a.HP8663A(DEFAULT_HP_8663A_SIG_GEN_RESOURCE)
        siggy_name = "hp8663a"

    print(siggy_name)

    power_meter_resource = DEFAULT_POWER_METER_RESOURCE

    readings = []
    with siggy as siggen:
        siggen.reset()
        siggen.system_preset()
        siggen.set_output(False)

        try:
            with hp_436a.HP436A(power_meter_resource) as pm:
                pm.set_range(pm.Range.Auto)
                pm.set_mode(pm.Mode.dBm)
                pm.set_cal_factor(pm.CalFactor.Disable)
                reference_dBm = read_reference(pm, sensor_info)

                for power_level_dBm in power_levels_dBm:
                    assert sensor_info.min_dBm <= power_level_dBm <= sensor_info.max_dBm

                    siggen.set_output(False)
                    print("zeroing....")
                    pm.zero_meter()
                    try:
                        siggen.set_power(power_level_dBm)
                    except ValueError:
                        print(f"{power_level_dBm} dBm is out of range")
                        continue

                    siggen.set_output(True)

                    for hz, cf, _rho in sensor_info.cal_points:
                        print(f"frequency set to {hz} Hz")
                        try:
                            siggen.set_frequency(hz)
                        except ValueError:
                            print(f"{hz} Hz is out of range")
                            continue

                        time.sleep(1.0)
                        try:
                            measured_dBm = pm.read_with_settling_dBm()
                        except TimeoutError:
                            print("timeout!")
                            continue
                        corrected_measured_dBm = corrected_dBm(measured_dBm, cf)
                        print(f"power_level: {power_level_dBm} dBm, ", end="")
                        print(f"corrected: {corrected_measured_dBm:6.2f} dBm, ", end="")
                        abs_err_dB = abs(corrected_measured_dBm - power_level_dBm)
                        print(f"abs_error_dB: {abs_err_dB:4.2f} dB")
                        readings.append(
                            {
                                "hz": hz,
                                "cf": cf,
                                "power_level_dBm": power_level_dBm,
                                "measured_dBm": measured_dBm,
                                "corrected_measured_dBm": corrected_measured_dBm,
                                "reference_dBm": reference_dBm,
                                "expected_reference_dBm": expected_reference_dBm(
                                    sensor_info
                                ),
                            }
                        )
        finally:
            siggen.set_output(False)

    df = pd.DataFrame(readings)
    print(df)

    yyyymmdd = datetime.datetime.now().astimezone().strftime("%Y%m%d")
    output_basename = (
        f"sensor_{sensor_info.model}_SN{sensor_info.serial}_{siggy_name}_{yyyymmdd}"
    )
    df.to_csv(output_basename + ".csv", index=False)

    return 0
