"""Deduplicated arrival / dwell / departure counting for station objects."""

from __future__ import annotations

from dataclasses import dataclass

from taktview.geometry import bbox_center, bbox_iou
from taktview.matcher import ObjectMatch


@dataclass
class Track:
    object_id: str
    object_name: str
    bbox: tuple[float, float, float, float]
    first_seen: float
    last_seen: float
    confidence: float
    track_id: int = 0


@dataclass(frozen=True)
class CompletedCount:
    object_id: str
    object_name: str
    confidence: float
    dwell_s: float


class CountTracker:
    def __init__(
        self,
        min_dwell_s: float = 2.0,
        exit_grace_s: float = 1.2,
        cooldown_s: float = 1.0,
        max_match_dist: float = 0.08,
    ) -> None:
        self.min_dwell_s = min_dwell_s
        self.exit_grace_s = exit_grace_s
        self.cooldown_s = cooldown_s
        self.max_match_dist = max_match_dist
        self._tracks: dict[str, list[Track]] = {}
        self._last_count_at: dict[int, float] = {}
        self._next_track_id = 1

    def update(
        self, station_id: str, now: float, matches: list[ObjectMatch]
    ) -> list[CompletedCount]:
        del station_id
        completed: list[CompletedCount] = []
        by_object: dict[str, list[ObjectMatch]] = {}
        for match in matches:
            by_object.setdefault(match.object_id, []).append(match)
        object_ids = set(self._tracks) | set(by_object)
        for object_id in object_ids:
            tracks = self._tracks.setdefault(object_id, [])
            unmatched = list(by_object.get(object_id, []))
            assignment = _hungarian_assign(tracks, unmatched, self.max_match_dist)
            used: set[int] = set()
            for track_index, match_index in assignment:
                hit = unmatched[match_index]
                track = tracks[track_index]
                track.bbox = hit.bbox
                track.last_seen = now
                track.confidence = max(track.confidence, hit.confidence)
                used.add(match_index)
            for index, hit in enumerate(unmatched):
                if index in used:
                    continue
                tracks.append(
                    Track(
                        object_id=hit.object_id,
                        object_name=hit.object_name,
                        bbox=hit.bbox,
                        first_seen=now,
                        last_seen=now,
                        confidence=hit.confidence,
                        track_id=self._alloc_track_id(),
                    )
                )
            kept: list[Track] = []
            for track in tracks:
                if now - track.last_seen <= self.exit_grace_s:
                    kept.append(track)
                    continue
                dwell = track.last_seen - track.first_seen
                last = self._last_count_at.get(track.track_id)
                cooled = last is None or (now - last) >= self.cooldown_s
                if dwell >= self.min_dwell_s and cooled:
                    completed.append(
                        CompletedCount(
                            object_id=track.object_id,
                            object_name=track.object_name,
                            confidence=track.confidence,
                            dwell_s=dwell,
                        )
                    )
                    self._last_count_at[track.track_id] = now
            self._tracks[object_id] = kept
        return completed

    def present(self, station_id: str, now: float) -> dict[str, int]:
        del station_id
        counts: dict[str, int] = {}
        for object_id, tracks in self._tracks.items():
            live = [track for track in tracks if now - track.last_seen <= self.exit_grace_s]
            if live:
                counts[object_id] = len(live)
        return counts

    def _alloc_track_id(self) -> int:
        track_id = self._next_track_id
        self._next_track_id += 1
        return track_id


def _pair_cost(track: Track, candidate: ObjectMatch, max_dist: float) -> float | None:
    iou = bbox_iou(track.bbox, candidate.bbox)
    tx, ty = bbox_center(track.bbox)
    cx, cy = bbox_center(candidate.bbox)
    dist = ((tx - cx) ** 2 + (ty - cy) ** 2) ** 0.5
    if iou < 0.15 and dist > max_dist:
        return None
    return -(iou + max(0.0, 1.0 - dist))


def _hungarian_assign(
    tracks: list[Track], candidates: list[ObjectMatch], max_dist: float
) -> list[tuple[int, int]]:
    if not tracks or not candidates:
        return []
    n = len(tracks)
    m = len(candidates)
    size = max(n, m)
    inf = 1e6
    cost = [[inf] * size for _ in range(size)]
    allowed: dict[tuple[int, int], bool] = {}
    for i, track in enumerate(tracks):
        for j, candidate in enumerate(candidates):
            pair = _pair_cost(track, candidate, max_dist)
            if pair is None:
                continue
            cost[i][j] = pair
            allowed[(i, j)] = True
    assignment = _kuhn_munkres(cost)
    result: list[tuple[int, int]] = []
    for i, j in assignment:
        if i < n and j < m and allowed.get((i, j)):
            result.append((i, j))
    return result


def _kuhn_munkres(cost: list[list[float]]) -> list[tuple[int, int]]:
    """Minimal Hungarian algorithm for small square cost matrices."""
    n = len(cost)
    u = [0.0] * (n + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
    way = [0] * (n + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            for j in range(1, n + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j] = cur
                    way[j] = j0
                if minv[j] < delta:
                    delta = minv[j]
                    j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    result: list[tuple[int, int]] = []
    for j in range(1, n + 1):
        if p[j] != 0:
            result.append((p[j] - 1, j - 1))
    return result


def _best_association(
    track: Track, candidates: list[ObjectMatch], max_dist: float
) -> ObjectMatch | None:
    best: ObjectMatch | None = None
    best_score = -1.0
    tx, ty = bbox_center(track.bbox)
    for candidate in candidates:
        iou = bbox_iou(track.bbox, candidate.bbox)
        cx, cy = bbox_center(candidate.bbox)
        dist = ((tx - cx) ** 2 + (ty - cy) ** 2) ** 0.5
        if iou < 0.15 and dist > max_dist:
            continue
        score = iou + max(0.0, 1.0 - dist)
        if score > best_score:
            best_score = score
            best = candidate
    return best
