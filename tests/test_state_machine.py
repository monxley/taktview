from taktview.config import StationConfig
from taktview.models import StationObservation
from taktview.state_machine import StationStateMachine

STATION = StationConfig(
    id="station-a",
    name="Assembly A",
    camera_id="cam-demo",
    polygon=[(0.1, 0.1), (0.4, 0.1), (0.4, 0.8), (0.1, 0.8)],
    present_after_s=2.0,
    absent_after_s=5.0,
    phone_after_s=3.0,
    idle_after_s=4.0,
    motion_threshold=0.02,
    alert_cooldown_s=10.0,
)


def obs(occupied: bool, phone: bool = False, motion: float = 0.1) -> StationObservation:
    centroid = (0.2, 0.4) if occupied else None
    return StationObservation(occupied=occupied, phone=phone, motion=motion, centroid=centroid)


def test_brief_walk_by_does_not_leave_absent() -> None:
    machine = StationStateMachine(STATION, now=0.0)
    assert machine.update(0.5, obs(True)) is None
    assert machine.state == "absent"
    assert machine.update(1.0, obs(False)) is None
    assert machine.state == "absent"


def test_present_hysteresis_enters_active() -> None:
    machine = StationStateMachine(STATION, now=0.0)
    machine.update(0.0, obs(True))
    change = machine.update(2.0, obs(True))
    assert change is not None
    assert change.previous == "absent"
    assert machine.state == "active"


def test_absent_requires_vacant_hold() -> None:
    machine = StationStateMachine(STATION, now=0.0)
    machine.update(0.0, obs(True))
    machine.update(2.0, obs(True))
    assert machine.state == "active"
    machine.update(3.0, obs(False))
    assert machine.state == "active"
    change = machine.update(8.0, obs(False))
    assert change is not None
    assert machine.state == "absent"


def test_phone_and_idle_debounce() -> None:
    machine = StationStateMachine(STATION, now=0.0)
    machine.update(0.0, obs(True, motion=0.1))
    machine.update(2.0, obs(True, motion=0.1))
    assert machine.state == "active"
    machine.update(2.5, obs(True, motion=0.0))
    machine.update(6.5, obs(True, motion=0.0))
    assert machine.state == "idle"
    machine.update(7.0, obs(True, phone=True, motion=0.0))
    assert machine.state == "idle"
    machine.update(10.0, obs(True, phone=True, motion=0.0))
    assert machine.state == "phone"
