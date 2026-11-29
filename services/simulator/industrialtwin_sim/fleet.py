"""Fleet loading for the simulator. The schema lives in ``industrialtwin_common.fleet``."""

from pathlib import Path

from industrialtwin_common.fleet import Fleet, Limit, Limits, MachineSpec
from industrialtwin_common.fleet import load_fleet as _load

DEFAULT_FLEET_FILE = Path(__file__).resolve().parent.parent / "fleet.json"

__all__ = ["DEFAULT_FLEET_FILE", "Fleet", "Limit", "Limits", "MachineSpec", "load_fleet"]


def load_fleet(path: Path = DEFAULT_FLEET_FILE) -> Fleet:
    return _load(path)
