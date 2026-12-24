# Integration contracts

These schemas describe optional Pro webhook payloads. The Apache-2.0 runtime in this repository does not ship 1C, Bitrix24, or MES/ERP connectors. Use the contracts when you build a local adapter.

JSON Schema dialect: **Draft 2020-12**.

Secrets, portal tokens, and webhook URLs belong in environment variables. Example payloads use placeholder identifiers only.

## Contracts

| System | Schema | Example payload | Purpose |
| --- | --- | --- | --- |
| 1C | [`schemas/1c-production-downtime-event.schema.json`](../schemas/1c-production-downtime-event.schema.json) | [`schemas/1c-production-downtime-event.example.json`](../schemas/1c-production-downtime-event.example.json) | Production and downtime event push |
| Bitrix24 | [`schemas/bitrix24-alert-task.schema.json`](../schemas/bitrix24-alert-task.schema.json) | [`schemas/bitrix24-alert-task.example.json`](../schemas/bitrix24-alert-task.example.json) | Alert / task creation |
| MES / ERP | [`schemas/mes-erp-shift-oee.schema.json`](../schemas/mes-erp-shift-oee.schema.json) | [`schemas/mes-erp-shift-oee.example.json`](../schemas/mes-erp-shift-oee.example.json) | Shift summary and OEE availability |

Validate examples with the unit tests:

```bash
pytest tests/test_schemas.py
```

## 1C production / downtime events

Push one event per station state change that the site wants in 1C.

Required fields: `schema_version`, `event_id`, `event_type`, `occurred_at`, `station_id`, `shift_id`, `source`.

`event_type` is one of `production`, `downtime_start`, `downtime_end`, `unplanned_stop`.

Do not send employee names, badge numbers, or face crops.

## Bitrix24 alert / task

The payload matches a `tasks.task.add` style body. `GROUP_ID` and `RESPONSIBLE_ID` are Bitrix24 workgroup and assignee placeholders, not Taktview user accounts.

Keep the incoming-webhook token in the environment, for example `TAKTVIEW_BITRIX24_WEBHOOK`. Never commit the token or a live portal URL.

Alert text stays station-scoped: idle, absent, phone-in-zone, danger-zone intrusion, or unplanned stop.

## MES / ERP shift summary

The MES/ERP payload carries the same availability fields as `taktview.oee`:

- `planned_production_seconds`
- `downtime_seconds`
- `unplanned_stop_seconds`
- `active_seconds`
- `availability` (`active_seconds / planned_production_seconds`, or `null` when planned time is zero)
- optional `mtbf_seconds` and `mttr_seconds`

`station_id` may be a real station or `*` for a shift roll-up. There is no employee ranking field.

## Privacy and transport

- Send anonymized station events only.
- Prefer HTTPS on the plant network. Terminate TLS on a reverse proxy you operate.
- Keep Taktview login enabled (`AdminTakt` or the site admin account).
- Recording stays off unless an operator enables it.

## Station OEE helper

`src/taktview/oee.py` is a pure calculator. It does not open sockets or write to 1C / MES. Feed it planned time, downtime, unplanned stops, and active seconds collected from station events.
