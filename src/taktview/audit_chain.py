"""Tamper-evident Merkle audit chain for exported production aggregates.

Each exported batch is hashed with BLAKE3 (pure-Python implementation, or
the optional ``blake3`` package when present). SHA-256 is the last-resort
fallback. Records store only hashes and aggregate metadata — never frames.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from taktview.blake3_pure import blake3_hex

HashAlg = Literal["blake3", "sha256"]
GENESIS = "0" * 64


def preferred_algorithm() -> HashAlg:
    return "blake3"


def hash_bytes(data: bytes, algorithm: HashAlg | None = None) -> str:
    alg = algorithm or preferred_algorithm()
    if alg == "blake3":
        try:
            import blake3 as blake3_pkg

            return str(blake3_pkg.blake3(data).hexdigest())
        except ImportError:
            return blake3_hex(data)
    if alg == "sha256":
        return hashlib.sha256(data).hexdigest()
    raise ValueError(f"unsupported hash algorithm: {alg}")


def canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def merkle_root(leaves: list[str], algorithm: HashAlg | None = None) -> str:
    if not leaves:
        return hash_bytes(b"", algorithm)
    level = list(leaves)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        nxt: list[str] = []
        for i in range(0, len(level), 2):
            nxt.append(hash_bytes((level[i] + level[i + 1]).encode("ascii"), algorithm))
        level = nxt
    return level[0]


def batch_leaves(payload: Any, algorithm: HashAlg | None = None) -> list[str]:
    if isinstance(payload, dict) and isinstance(payload.get("stations"), list):
        items = payload["stations"]
        if items:
            return [hash_bytes(canonical_json(item), algorithm) for item in items]
    if isinstance(payload, list) and payload:
        return [hash_bytes(canonical_json(item), algorithm) for item in payload]
    return [hash_bytes(canonical_json(payload), algorithm)]


@dataclass(frozen=True)
class ChainRecord:
    index: int
    timestamp: str
    prev_hash: str
    payload_hash: str
    merkle_root: str
    record_hash: str
    algorithm: HashAlg
    kind: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "prev_hash": self.prev_hash,
            "payload_hash": self.payload_hash,
            "merkle_root": self.merkle_root,
            "record_hash": self.record_hash,
            "algorithm": self.algorithm,
            "kind": self.kind,
        }


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    length: int
    head: str
    algorithm: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "length": self.length,
            "head": self.head,
            "algorithm": self.algorithm,
            "error": self.error,
        }


def _record_hash(fields: dict[str, Any], algorithm: HashAlg) -> str:
    body = {
        "index": fields["index"],
        "timestamp": fields["timestamp"],
        "prev_hash": fields["prev_hash"],
        "payload_hash": fields["payload_hash"],
        "merkle_root": fields["merkle_root"],
        "algorithm": fields["algorithm"],
        "kind": fields["kind"],
    }
    return hash_bytes(canonical_json(body), algorithm)


class AuditChain:
    """Append-only JSONL Merkle log of exported aggregate batches."""

    def __init__(self, path: str | Path, algorithm: HashAlg | None = None) -> None:
        self.path = Path(path)
        self.algorithm: HashAlg = algorithm or preferred_algorithm()

    def _read_records(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if not text:
                continue
            item = json.loads(text)
            if not isinstance(item, dict):
                raise ValueError("audit chain record must be an object")
            records.append(item)
        return records

    def head(self) -> str:
        records = self._read_records()
        if not records:
            return GENESIS
        return str(records[-1].get("record_hash", GENESIS))

    def __len__(self) -> int:
        return len(self._read_records())

    def append_batch(self, payload: Any, *, kind: str = "aggregates") -> ChainRecord:
        records = self._read_records()
        prev = str(records[-1]["record_hash"]) if records else GENESIS
        leaves = batch_leaves(payload, self.algorithm)
        payload_hash = hash_bytes(canonical_json(payload), self.algorithm)
        root = merkle_root(leaves, self.algorithm)
        fields = {
            "index": len(records),
            "timestamp": datetime.now(UTC).isoformat(),
            "prev_hash": prev,
            "payload_hash": payload_hash,
            "merkle_root": root,
            "algorithm": self.algorithm,
            "kind": kind,
        }
        record = ChainRecord(
            index=len(records),
            timestamp=str(fields["timestamp"]),
            prev_hash=prev,
            payload_hash=payload_hash,
            merkle_root=root,
            record_hash=_record_hash(fields, self.algorithm),
            algorithm=self.algorithm,
            kind=kind,
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record.to_dict(), separators=(",", ":")) + "\n")
        sidecar = self.path.with_suffix(self.path.suffix + ".payloads.jsonl")
        with sidecar.open("a", encoding="utf-8") as handle:
            handle.write(canonical_json(payload).decode("utf-8") + "\n")
        return record

    def verify(self, *, check_payloads: bool = True) -> VerifyResult:
        try:
            records = self._read_records()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return VerifyResult(False, 0, GENESIS, self.algorithm, str(exc))
        payloads: list[Any] = []
        sidecar = self.path.with_suffix(self.path.suffix + ".payloads.jsonl")
        if check_payloads and sidecar.exists():
            try:
                for line in sidecar.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        payloads.append(json.loads(line))
            except (OSError, json.JSONDecodeError) as exc:
                return VerifyResult(False, len(records), GENESIS, self.algorithm, str(exc))
            if len(payloads) != len(records):
                return VerifyResult(
                    False,
                    len(records),
                    GENESIS,
                    self.algorithm,
                    "payload sidecar length does not match the chain",
                )
        prev = GENESIS
        algorithm: HashAlg = self.algorithm
        for expected_index, record in enumerate(records):
            try:
                algorithm = record["algorithm"]
                if algorithm not in {"blake3", "sha256"}:
                    raise ValueError(f"unknown algorithm {algorithm}")
                if int(record["index"]) != expected_index:
                    raise ValueError(f"index gap at {expected_index}")
                if str(record["prev_hash"]) != prev:
                    raise ValueError(f"broken link at index {expected_index}")
                recomputed = _record_hash(record, algorithm)
                if recomputed != str(record["record_hash"]):
                    raise ValueError(f"record hash mismatch at index {expected_index}")
                if check_payloads and payloads:
                    payload = payloads[expected_index]
                    payload_hash = hash_bytes(canonical_json(payload), algorithm)
                    if payload_hash != str(record["payload_hash"]):
                        raise ValueError(f"payload hash mismatch at index {expected_index}")
                    root = merkle_root(batch_leaves(payload, algorithm), algorithm)
                    if root != str(record["merkle_root"]):
                        raise ValueError(f"merkle root mismatch at index {expected_index}")
            except (KeyError, TypeError, ValueError) as exc:
                return VerifyResult(
                    False,
                    len(records),
                    prev,
                    str(record.get("algorithm", self.algorithm)),
                    str(exc),
                )
            prev = str(record["record_hash"])
        return VerifyResult(True, len(records), prev, algorithm if records else self.algorithm)


def default_chain_path(database_path: str | Path) -> Path:
    return Path(database_path).expanduser().resolve().parent / "audit-chain.jsonl"


def verify_chain_path(path: str | Path) -> VerifyResult:
    chain = AuditChain(path)
    records_exist = Path(path).exists()
    if records_exist:
        first = chain._read_records()
        if first:
            alg = first[0].get("algorithm", "blake3")
            if alg in {"blake3", "sha256"}:
                chain.algorithm = alg
    return chain.verify()
