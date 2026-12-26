from __future__ import annotations

import json
from pathlib import Path

import pytest

from taktview.__main__ import main
from taktview.audit_chain import AuditChain, hash_bytes, merkle_root, verify_chain_path
from taktview.blake3_pure import blake3_hex


def test_pure_blake3_matches_official_empty_vector() -> None:
    assert blake3_hex(b"") == "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262"
    assert hash_bytes(b"taktview-aggregates") == blake3_hex(b"taktview-aggregates")


def test_merkle_root_changes_when_a_leaf_changes() -> None:
    leaves = [hash_bytes(b"a"), hash_bytes(b"b"), hash_bytes(b"c")]
    root = merkle_root(leaves)
    tampered = [hash_bytes(b"a"), hash_bytes(b"B"), hash_bytes(b"c")]
    assert root != merkle_root(tampered)
    from taktview.audit_chain import batch_leaves

    leaves = batch_leaves({"stations": [{"station_id": "only"}]})
    assert merkle_root(leaves) == leaves[0]


def test_chain_appends_and_verifies(tmp_path: Path) -> None:
    chain = AuditChain(tmp_path / "audit-chain.jsonl")
    first = chain.append_batch(
        {"stations": [{"station_id": "a", "active_s": 10.0}, {"station_id": "b", "active_s": 4.0}]}
    )
    second = chain.append_batch({"stations": [{"station_id": "a", "active_s": 12.0}]})
    assert first.index == 0
    assert second.prev_hash == first.record_hash
    result = chain.verify()
    assert result.ok is True
    assert result.length == 2
    assert result.head == second.record_hash
    assert result.algorithm == "blake3"


def test_tampered_payload_fails_verification(tmp_path: Path) -> None:
    path = tmp_path / "audit-chain.jsonl"
    chain = AuditChain(path)
    chain.append_batch({"stations": [{"station_id": "a", "visits": 3}]})
    sidecar = path.with_suffix(path.suffix + ".payloads.jsonl")
    payload = json.loads(sidecar.read_text(encoding="utf-8").splitlines()[0])
    payload["stations"][0]["visits"] = 99
    sidecar.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    result = chain.verify()
    assert result.ok is False
    assert result.error is not None
    assert "mismatch" in result.error


def test_tampered_record_hash_fails_verification(tmp_path: Path) -> None:
    path = tmp_path / "audit-chain.jsonl"
    chain = AuditChain(path)
    chain.append_batch({"stations": [{"station_id": "a", "visits": 1}]})
    record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    record["merkle_root"] = "ab" * 32
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    result = verify_chain_path(path)
    assert result.ok is False


def test_verify_chain_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "audit-chain.jsonl"
    chain = AuditChain(path)
    chain.append_batch({"stations": [{"station_id": "zone-1", "active_s": 8.0}]})
    try:
        main(["verify-chain", "--path", str(path)])
        raised = 0
    except SystemExit as exc:
        raised = int(exc.code or 0)
    captured = capsys.readouterr()
    assert raised == 0
    assert '"ok": true' in captured.out
    path.write_text(path.read_text(encoding="utf-8").replace("blake3", "sha256"), encoding="utf-8")
    try:
        main(["verify-chain", "--path", str(path)])
        failed = 0
    except SystemExit as exc:
        failed = int(exc.code or 0)
    assert failed == 1
