"""Object reference catalog. Stores object photos and descriptors, never camera frames."""

from __future__ import annotations

import json
import secrets
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from taktview.security import validate_object_id

ALLOWED_MIME = {"image/jpeg", "image/png", "image/jpg"}
JPEG_MAGIC = b"\xff\xd8"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class CatalogError(ValueError):
    """Raised when a reference upload or catalog mutation is invalid."""


@dataclass
class ObjectProfile:
    id: str
    name: str
    station_ids: list[str]
    operator_label: str = ""
    similarity_threshold: float = 0.55
    min_dwell_s: float = 2.0
    references: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "station_ids": self.station_ids,
            "operator_label": self.operator_label,
            "similarity_threshold": self.similarity_threshold,
            "min_dwell_s": self.min_dwell_s,
            "references": list(self.references),
            "reference_count": len(self.references),
        }


class ObjectCatalog:
    def __init__(
        self, root: str | Path, max_references: int = 8, max_upload_bytes: int = 2_000_000
    ):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_references = max_references
        self.max_upload_bytes = max_upload_bytes
        self._index_path = self.root / "catalog.json"
        self._profiles: dict[str, ObjectProfile] = {}
        self._load()

    def list_profiles(self) -> list[ObjectProfile]:
        return [profile for profile in self._profiles.values()]

    def get(self, object_id: str) -> ObjectProfile:
        try:
            validate_object_id(object_id)
        except ValueError as exc:
            raise CatalogError("unknown object") from exc
        try:
            return self._profiles[object_id]
        except KeyError as exc:
            raise CatalogError("unknown object") from exc

    def create(
        self,
        name: str,
        station_ids: list[str],
        operator_label: str = "",
        similarity_threshold: float = 0.55,
        min_dwell_s: float = 2.0,
    ) -> ObjectProfile:
        cleaned = name.strip()
        if not cleaned:
            raise CatalogError("object name must not be empty")
        if not station_ids:
            raise CatalogError("assign the object to at least one station")
        profile = ObjectProfile(
            id=f"obj-{uuid.uuid4().hex[:10]}",
            name=cleaned,
            station_ids=list(station_ids),
            operator_label=operator_label.strip(),
            similarity_threshold=similarity_threshold,
            min_dwell_s=min_dwell_s,
        )
        self._profiles[profile.id] = profile
        (self.root / profile.id).mkdir(parents=True, exist_ok=True)
        self._save()
        return profile

    def delete(self, object_id: str) -> None:
        self.get(object_id)
        self._profiles.pop(object_id)
        folder = self.root / object_id
        if folder.exists():
            shutil.rmtree(folder)
        self._save()

    def add_reference(
        self,
        object_id: str,
        payload: bytes,
        content_type: str | None,
        filename: str = "",
    ) -> ObjectProfile:
        profile = self.get(object_id)
        if len(profile.references) >= self.max_references:
            raise CatalogError(f"at most {self.max_references} reference photos are allowed")
        image = decode_reference_image(payload, content_type, filename, self.max_upload_bytes)
        ref_name = f"ref-{secrets.token_hex(8)}.png"
        folder = (self.root / object_id).resolve()
        if self.root.resolve() not in folder.parents and folder != self.root.resolve():
            raise CatalogError("invalid object id")
        path = folder / ref_name
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise CatalogError("could not store reference image")
        path.write_bytes(encoded.tobytes())
        profile.references.append(ref_name)
        self._save()
        return profile

    def load_reference_images(self, object_id: str) -> list[np.ndarray]:
        profile = self.get(object_id)
        images: list[np.ndarray] = []
        for name in profile.references:
            if Path(name).name != name or ".." in name:
                continue
            path = (self.root / object_id / name).resolve()
            if self.root.resolve() not in path.parents:
                continue
            image = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if image is not None:
                images.append(image)
        return images

    def _load(self) -> None:
        if not self._index_path.exists():
            return
        raw = json.loads(self._index_path.read_text(encoding="utf-8"))
        for item in raw.get("objects", []):
            profile = ObjectProfile(
                id=item["id"],
                name=item["name"],
                station_ids=list(item.get("station_ids", [])),
                operator_label=item.get("operator_label", ""),
                similarity_threshold=float(item.get("similarity_threshold", 0.55)),
                min_dwell_s=float(item.get("min_dwell_s", 2.0)),
                references=list(item.get("references", [])),
            )
            self._profiles[profile.id] = profile

    def _save(self) -> None:
        payload = {"objects": [profile.to_dict() for profile in self._profiles.values()]}
        tmp = self._index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self._index_path)


def decode_reference_image(
    payload: bytes,
    content_type: str | None,
    filename: str,
    max_upload_bytes: int,
) -> np.ndarray:
    if not payload:
        raise CatalogError("empty upload")
    if len(payload) > max_upload_bytes:
        raise CatalogError(f"reference photo exceeds {max_upload_bytes} bytes")
    mime = (content_type or "").split(";")[0].strip().lower()
    suffix = Path(filename).suffix.lower()
    if mime and mime not in ALLOWED_MIME:
        raise CatalogError("reference photos must be JPEG or PNG")
    if suffix and suffix not in {".jpg", ".jpeg", ".png"}:
        raise CatalogError("reference photos must be JPEG or PNG")
    if not (payload.startswith(JPEG_MAGIC) or payload.startswith(PNG_MAGIC)):
        raise CatalogError("file is not a valid JPEG or PNG image")
    array = np.frombuffer(payload, dtype=np.uint8)
    image = cv2.imdecode(array, cv2.IMREAD_COLOR)
    if image is None or image.size == 0:
        raise CatalogError("could not decode reference photo")
    if image.shape[0] < 16 or image.shape[1] < 16:
        raise CatalogError("reference photo is too small")
    if image.shape[0] > 4096 or image.shape[1] > 4096:
        raise CatalogError("reference photo dimensions exceed 4096 pixels")
    if int(image.shape[0]) * int(image.shape[1]) > 16_000_000:
        raise CatalogError("reference photo pixel count is too large")
    return image
