"""Where instruments' calibration backups go: the repository's cal_backups/."""

from pathlib import Path

CAL_BACKUPS = Path(__file__).resolve().parents[2] / "cal_backups"
