"""Rolling takt / cycle-time from object exits and workstation cycles."""

from __future__ import annotations

from collections import defaultdict, deque


class TaktTracker:
    """Keep a short window of completed cycle lengths per station."""

    def __init__(self, window: int = 8) -> None:
        self.window = max(1, window)
        self._cycles: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=self.window))
        self._last_object_exit: dict[str, float] = {}
        self._occupied_since: dict[str, float] = {}

    def mark_occupied(self, station_id: str, now: float, occupied: bool) -> float | None:
        """Record a workstation cycle when an occupied stretch ends."""
        if occupied:
            self._occupied_since.setdefault(station_id, now)
            return None
        started = self._occupied_since.pop(station_id, None)
        if started is None:
            return None
        duration = max(0.0, now - started)
        if duration <= 0:
            return None
        # Object-exit intervals take priority once the counter has produced them.
        if station_id in self._last_object_exit:
            return None
        self._cycles[station_id].append(duration)
        return duration

    def mark_object_exit(self, station_id: str, now: float) -> float | None:
        previous = self._last_object_exit.get(station_id)
        self._last_object_exit[station_id] = now
        if previous is None:
            self._cycles[station_id].clear()
            return None
        duration = max(0.0, now - previous)
        if duration <= 0:
            return None
        self._cycles[station_id].append(duration)
        return duration

    def snapshot(self, station_id: str) -> tuple[float | None, float | None]:
        values = list(self._cycles.get(station_id, ()))
        if not values:
            return None, None
        rolling = sum(values) / len(values)
        return rolling, values[-1]
