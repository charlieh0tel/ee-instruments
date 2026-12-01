#!/usr/bin/env python

import sys
from pathlib import Path

from ee_instruments import cal_rf_sensor

SENSOR_INFO = cal_rf_sensor.load_sensor(
    Path(__file__).parent / "sensors" / "8482A_SN2652A12432.toml"
)


def main(argv):
    return cal_rf_sensor.run(argv, SENSOR_INFO, SENSOR_INFO.levels_dBm)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
