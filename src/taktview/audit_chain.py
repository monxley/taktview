"""Tamper-evident Merkle audit chain for exported production aggregates.

Each exported batch is hashed with BLAKE3 (pure-Python implementation, or
the optional ``blake3`` package when present). SHA-256 is the last-resort
fallback. Records store only hashes and aggregate metadata — never frames.

Merkle trees follow RFC 6962 with ``monxley-crypto/v1`` domain separation:
leaf = HASH(0x00 || data), node = HASH(0x01 || left || right), split at the
largest power of two strictly less than n. Canonical JSON follows RFC 8785.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from taktview.blake3_pure import blake3_hex

HashAlg = Literal["blake3", "sha256"]
GENESIS = "0" * 64
TREE_LABEL = "monxley-crypto/v1"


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


def _jcs_number(value: float | int) -> str:
    if isinstance(value, bool):
        raise TypeError("boolean is not a JSON number")
    if isinstance(value, int):
        return str(value)
    if not isinstance(value, float):
        raise TypeError("unsupported number")
    if value != value or value in {float("inf"), float("-inf")}:
        raise ValueError("non-finite numbers are not valid JCS")
    if value == 0.0:
        return "0"
    text = format(value, ".16g")
    if "e" in text or "E" in text:
        mantissa, exp = text.lower().split("e")
        return f"{mantissa}e{int(exp)}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _jcs_encode(payload: Any) -> str:
    if payload is None:
        return "null"
    if payload is True:
        return "true"
    if payload is False:
        return "false"
    if isinstance(payload, str):
        return json.dumps(payload, ensure_ascii=False)
    if isinstance(payload, int) and not isinstance(payload, bool):
        return str(payload)
    if isinstance(payload, float):
        return _jcs_number(payload)
    if isinstance(payload, list):
        return "[" + ",".join(_jcs_encode(item) for item in payload) + "]"
    if isinstance(payload, dict):
        items = []
        for key in sorted(payload, key=lambda item: item.encode("utf-16-be")):
            if not isinstance(key, str):
                raise TypeError("JCS object keys must be strings")
            items.append(json.dumps(key, ensure_ascii=False) + ":" + _jcs_encode(payload[key]))
        return "{" + ",".join(items) + "}"
    return json.dumps(payload, ensure_ascii=False, default=str)


def canonical_json(payload: Any) -> bytes:
    return _jcs_encode(payload).encode("utf-8")


def _largest_power_of_two_lt(n: int) -> int:
    k = 1
    while (k << 1) < n:
        k <<= 1
    return k


def _leaf_hash(data: bytes, algorithm: HashAlg | None = None) -> bytes:
    return bytes.fromhex(hash_bytes(b"\x00" + data, algorithm))


def _node_hash(left: bytes, right: bytes, algorithm: HashAlg | None = None) -> bytes:
    return bytes.fromhex(hash_bytes(b"\x01" + left + right, algorithm))


def merkle_root_bytes(leaves: list[bytes], algorithm: HashAlg | None = None) -> bytes:
    if not leaves:
        return bytes.fromhex(hash_bytes(b"", algorithm))
    if len(leaves) == 1:
        return leaves[0]
    split = _largest_power_of_two_lt(len(leaves))
    left = merkle_root_bytes(leaves[:split], algorithm)
    right = merkle_root_bytes(leaves[split:], algorithm)
    return _node_hash(left, right, algorithm)


def merkle_root(leaves: list[str], algorithm: HashAlg | None = None) -> str:
    decoded: list[bytes] = []
    for item in leaves:
        try:
            decoded.append(bytes.fromhex(item))
        except ValueError:
            decoded.append(_leaf_hash(item.encode("utf-8"), algorithm))
    return merkle_root_bytes(decoded, algorithm).hex()


def batch_leaves(payload: Any, algorithm: HashAlg | None = None) -> list[str]:
    if isinstance(payload, dict) and isinstance(payload.get("stations"), list):
        items = payload["stations"]
        if items:
            return [_leaf_hash(canonical_json(item), algorithm).hex() for item in items]
    if isinstance(payload, list) and payload:
        return [_leaf_hash(canonical_json(item), algorithm).hex() for item in payload]
    return [_leaf_hash(canonical_json(payload), algorithm).hex()]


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
    tree: str = TREE_LABEL
    signature: str | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "index": self.index,
            "timestamp": self.timestamp,
            "prev_hash": self.prev_hash,
            "payload_hash": self.payload_hash,
            "merkle_root": self.merkle_root,
            "record_hash": self.record_hash,
            "algorithm": self.algorithm,
            "kind": self.kind,
            "tree": self.tree,
        }
        if self.signature:
            payload["signature"] = self.signature
        return payload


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
        "tree": fields.get("tree", TREE_LABEL),
    }
    return hash_bytes(canonical_json(body), algorithm)


def _load_signing_key() -> Any | None:
    raw = os.environ.get("TAKTVIEW_AUDIT_SIGNING_KEY", "").strip()
    if not raw:
        return None
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    try:
        seed = bytes.fromhex(raw) if len(raw) == 64 else __import__("base64").b64decode(raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("TAKTVIEW_AUDIT_SIGNING_KEY must be hex or base64") from exc
    if len(seed) != 32:
        raise ValueError("TAKTVIEW_AUDIT_SIGNING_KEY must be 32 bytes")
    return Ed25519PrivateKey.from_private_bytes(seed)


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
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        with lock_path.open("a+", encoding="utf-8") as lock_handle:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            try:
                return self._append_locked(payload, kind=kind)
            finally:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)

    def _append_locked(self, payload: Any, *, kind: str) -> ChainRecord:
        records = self._read_records()
        if records:
            previous_alg = records[-1].get("algorithm")
            if previous_alg != self.algorithm:
                raise ValueError("refusing to switch hash algorithm mid-chain")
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
            "tree": TREE_LABEL,
        }
        signature = None
        signer = _load_signing_key()
        record_hash = _record_hash(fields, self.algorithm)
        if signer is not None:
            signature = signer.sign(bytes.fromhex(record_hash)).hex()
        record = ChainRecord(
            index=len(records),
            timestamp=str(fields["timestamp"]),
            prev_hash=prev,
            payload_hash=payload_hash,
            merkle_root=root,
            record_hash=record_hash,
            algorithm=self.algorithm,
            kind=kind,
            tree=TREE_LABEL,
            signature=signature,
        )
        line = json.dumps(record.to_dict(), separators=(",", ":")) + "\n"
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        sidecar = self.path.with_suffix(self.path.suffix + ".payloads.jsonl")
        with sidecar.open("a", encoding="utf-8") as handle:
            handle.write(canonical_json(payload).decode("utf-8") + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def verify(self, *, check_payloads: bool = True) -> VerifyResult:
        try:
            records = self._read_records()
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return VerifyResult(False, 0, GENESIS, self.algorithm, str(exc))
        payloads: list[Any] = []
        sidecar = self.path.with_suffix(self.path.suffix + ".payloads.jsonl")
        if check_payloads:
            if records and not sidecar.exists():
                return VerifyResult(
                    False,
                    len(records),
                    GENESIS,
                    self.algorithm,
                    "payload sidecar is missing",
                )
            if sidecar.exists():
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
        seen_algorithm: str | None = None
        for expected_index, record in enumerate(records):
            try:
                algorithm = record["algorithm"]
                if algorithm not in {"blake3", "sha256"}:
                    raise ValueError(f"unknown algorithm {algorithm}")
                if seen_algorithm is None:
                    seen_algorithm = algorithm
                elif algorithm != seen_algorithm:
                    raise ValueError("hash algorithm switched mid-chain")
                if int(record["index"]) != expected_index:
                    raise ValueError(f"index gap at {expected_index}")
                if str(record["prev_hash"]) != prev:
                    raise ValueError(f"broken link at index {expected_index}")
                recomputed = _record_hash(record, algorithm)
                if recomputed != str(record["record_hash"]):
                    raise ValueError(f"record hash mismatch at index {expected_index}")
                if check_payloads:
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
