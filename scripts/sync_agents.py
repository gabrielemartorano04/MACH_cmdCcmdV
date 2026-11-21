"""Sync the modular agent/ package from booking_centre/agent/ to all other ASST agents."""
from __future__ import annotations

import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULES = ("agent.py", "common.py", "nlp.py", "slots.py", "gp.py", "booking.py", "facility.py")
TARGETS = ("gp", "hospital", "specialist", "family_counseling")


def main() -> None:
    src_dir = ROOT / "booking_centre" / "agent"
    for target in TARGETS:
        dst_dir = ROOT / target / "agent"
        for name in MODULES:
            shutil.copy2(src_dir / name, dst_dir / name)
        print(f"Synced {len(MODULES)} modules -> {target}/agent/")


if __name__ == "__main__":
    main()
