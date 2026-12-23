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
        self._last_count_at: dict[str, float] = {}

    def update(
        self, station_id: str, now: float, matches: list[ObjectMatch]
    ) -> list[CompletedCount]:
        completed: list[CompletedCount] = []
        by_object: dict[str, list[ObjectMatch]] = {}
        for match in matches:
            by_object.setdefault(match.object_id, []).append(match)
        object_ids = set(self._tracks) | set(by_object)
        for object_id in object_ids:
            key = f"{station_id}:{object_id}"
            tracks = self._tracks.setdefault(object_id, [])
            unmatched = list(by_object.get(object_id, []))
            for track in tracks:
                hit = _best_association(track, unmatched, self.max_match_dist)
                if hit is None:
                    continue
                unmatched.remove(hit)
                track.bbox = hit.bbox
                track.last_seen = now
                track.confidence = max(track.confidence, hit.confidence)
            for hit in unmatched:
                tracks.append(
                    Track(
                        object_id=hit.object_id,
                        object_name=hit.object_name,
                        bbox=hit.bbox,
                        first_seen=now,
                        last_seen=now,
                        confidence=hit.confidence,
                    )
                )
            kept: list[Track] = []
            for track in tracks:
                if now - track.last_seen <= self.exit_grace_s:
                    kept.append(track)
                    continue
                dwell = track.last_seen - track.first_seen
                last = self._last_count_at.get(key)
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
                    self._last_count_at[key] = now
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
