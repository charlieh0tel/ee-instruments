#!/usr/bin/env python
"""Compare a sensor's runs of one day on two generators.

    rs_vs_hp.py

For each sensor and day with runs in the working directory
(`sensor_<model>_SN<serial>_<generator>_<yyyymmdd>.csv`), writes the runs
together as `<model>_SN<serial>_<yyyymmdd>.parquet` and the difference
between the two generators' corrected readings as
`<model>_SN<serial>_<yyyymmdd>_siggen_compare.png`, and shows it.
"""

import re
import sys
from pathlib import Path
from typing import NamedTuple

import matplotlib.pyplot as plt
import pandas as pd

from ee_instruments import csv_comments

# A run's CSV: model, serial number, generator, day.
RUN = re.compile(
    r"sensor_(?P<model>[a-zA-Z0-9]+)_(?P<sn>SN[a-zA-Z0-9]+)"
    r"_(?P<siggen>[a-zA-Z0-9]+)_(?P<yyyymmdd>\d{8})\.csv"
)


class Run(NamedTuple):
    """What a run's file name says."""

    model: str
    sn: str
    siggen: str
    yyyymmdd: str


def run(name: str) -> Run | None:
    """A run's CSV file name as its parts; None for another file's."""
    match = RUN.fullmatch(name)
    return None if match is None else Run(**match.groupdict())


def main(argv: list[str]) -> int:
    # (model, serial number, day) -> generator -> the run's CSV.
    days: dict[tuple[str, str, str], dict[str, Path]] = {}
    for csv in sorted(Path(".").glob("*.csv")):
        if (found := run(csv.name)) is not None:
            day = (found.model, found.sn, found.yyyymmdd)
            days.setdefault(day, {})[found.siggen] = csv

    for (model, sn, yyyymmdd), csvs in days.items():
        dfs = []
        for siggen, csv in csvs.items():
            df = pd.read_csv(csv, comment=csv_comments.COMMENT)
            df["siggen"] = siggen
            dfs.append(df)
        combined_df = pd.concat(dfs, ignore_index=True)
        print(f"{model} {sn} {yyyymmdd}: {len(csvs)}")

        outname = f"{model}_{sn}_{yyyymmdd}"
        combined_df.to_parquet(f"{outname}.parquet")

        siggens = sorted(combined_df["siggen"].unique())
        assert len(siggens) == 2
        siggen1 = siggens[0]
        siggen2 = siggens[1]

        df_pivot = combined_df.pivot_table(
            index=["hz", "power_level_dBm"],
            columns="siggen",
            values="corrected_measured_dBm",
        )

        df_pivot["difference_dB"] = df_pivot[siggen1] - df_pivot[siggen2]
        df_pivot.dropna(inplace=True)

        # Reset index to make 'hz' and 'power_level_dBm' columns again.
        df_pivot = df_pivot.reset_index()

        print(df_pivot)
        power_levels = df_pivot["power_level_dBm"].unique()

        plt.figure(figsize=(15, 10))
        for level in power_levels:
            df_subset = df_pivot[df_pivot["power_level_dBm"] == level]
            plt.plot(
                df_subset["hz"],
                df_subset["difference_dB"],
                label=f"Power Level: {level} dBm",
                marker="x",
            )
            max_abs_err = df_subset["difference_dB"].abs().max()
            x = df_subset.loc[df_subset["difference_dB"].abs().idxmax(), "hz"]
            y = df_subset.loc[
                df_subset["difference_dB"].abs().idxmax(), "difference_dB"
            ]
            x_text = 1.1 * x
            y_text = y + 0.1 * max_abs_err
            plt.annotate(
                f"Max Abs Err: {max_abs_err:.2f} dB",
                xy=(x, y),
                xytext=(x_text, y_text),
                arrowprops={"facecolor": "red", "shrink": 0.02},
            )

        plt.xscale("log")
        plt.xlabel("Frequency [Hz]")
        plt.ylabel(f"({siggen1} - {siggen2}) [dB]")
        plt.suptitle(outname)
        plt.title("Difference in Corrected Measured dBm vs. Frequency")
        plt.legend(title="Power Level")
        plt.grid(True, which="both", ls="--", linewidth=0.5)

        plt.savefig(outname + "_siggen_compare.png")

        plt.show()

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
