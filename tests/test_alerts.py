from taktview.alerts import AlertDispatcher
from taktview.config import AlertConfig


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_alert_cooldown_and_dry_run() -> None:
    clock = Clock()
    dispatcher = AlertDispatcher(AlertConfig(), clock=clock)
    first = dispatcher.maybe_alert("station-a", "Assembly A", "absent", 10.0, "cam-demo")
    second = dispatcher.maybe_alert("station-a", "Assembly A", "absent", 10.0, "cam-demo")
    assert first is True
    assert second is False
    clock.t = 10.0
    third = dispatcher.maybe_alert("station-a", "Assembly A", "absent", 10.0, "cam-demo")
    assert third is True
    assert all(item["channel"] == "dry-run" for item in dispatcher.sent)
    assert dispatcher.maybe_alert("station-a", "Assembly A", "active", 10.0, "cam-demo") is False
