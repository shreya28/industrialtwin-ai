import pytest

from industrialtwin_ml.data import MachineHistory
from industrialtwin_ml.synthetic import LIMITS, make_history, make_life

__all__ = ["LIMITS", "make_life"]


@pytest.fixture(scope="session")
def histories() -> list[MachineHistory]:
    return [
        make_history("PMP-1", "pump", 1),
        make_history("FAN-1", "fan", 2),
        make_history("GBX-1", "gearbox", 3),
    ]
