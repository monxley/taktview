from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlparse

import pytest

from tests.schema_validate import SchemaError, load_json, validate

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "schemas"

CONTRACTS = (
    (
        "1c-production-downtime-event.schema.json",
        "1c-production-downtime-event.example.json",
    ),
    (
        "bitrix24-alert-task.schema.json",
        "bitrix24-alert-task.example.json",
    ),
    (
        "mes-erp-shift-oee.schema.json",
        "mes-erp-shift-oee.example.json",
    ),
)

FORBIDDEN_KEYS = {
    "employee_id",
    "operator_id",
    "worker_id",
    "person_id",
    "face_id",
    "password",
    "token",
    "secret",
    "api_key",
}
ALLOWED_URL_HOSTS = {"json-schema.org", "taktview.example.invalid"}
URL_RE = re.compile(r"https?://[^\s\"']+")


@pytest.mark.parametrize(("schema_name", "example_name"), CONTRACTS)
def test_example_payload_matches_schema(schema_name: str, example_name: str) -> None:
    schema = load_json(SCHEMAS / schema_name)
    example = load_json(SCHEMAS / example_name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    validate(example, schema)


@pytest.mark.parametrize(("schema_name", "example_name"), CONTRACTS)
def test_schema_and_example_have_no_secrets_or_personal_fields(
    schema_name: str, example_name: str
) -> None:
    schema_text = (SCHEMAS / schema_name).read_text(encoding="utf-8")
    example_text = (SCHEMAS / example_name).read_text(encoding="utf-8")
    for blob in (schema_text, example_text):
        lowered = blob.lower()
        for match in URL_RE.findall(blob):
            host = urlparse(match).hostname
            assert host in ALLOWED_URL_HOSTS
        for key in FORBIDDEN_KEYS:
            assert f'"{key}"' not in lowered


def test_1c_example_rejects_unknown_event_type() -> None:
    schema = load_json(SCHEMAS / "1c-production-downtime-event.schema.json")
    example = load_json(SCHEMAS / "1c-production-downtime-event.example.json")
    example["event_type"] = "employee_rank"
    with pytest.raises(SchemaError):
        validate(example, schema)


def test_bitrix_example_rejects_missing_title() -> None:
    schema = load_json(SCHEMAS / "bitrix24-alert-task.schema.json")
    example = load_json(SCHEMAS / "bitrix24-alert-task.example.json")
    del example["fields"]["TITLE"]
    with pytest.raises(SchemaError):
        validate(example, schema)


def test_mes_availability_null_is_allowed_when_planned_time_is_zero() -> None:
    schema = load_json(SCHEMAS / "mes-erp-shift-oee.schema.json")
    example = load_json(SCHEMAS / "mes-erp-shift-oee.example.json")
    example["planned_production_seconds"] = 0
    example["downtime_seconds"] = 0
    example["unplanned_stop_seconds"] = 0
    example["active_seconds"] = 0
    example["availability"] = None
    example["failure_count"] = 0
    example["mtbf_seconds"] = None
    example["mttr_seconds"] = None
    validate(example, schema)


def test_mes_schema_rejects_availability_above_one() -> None:
    schema = load_json(SCHEMAS / "mes-erp-shift-oee.schema.json")
    example = load_json(SCHEMAS / "mes-erp-shift-oee.example.json")
    example["availability"] = 1.2
    with pytest.raises(SchemaError):
        validate(example, schema)
