from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from taktview.storage import EventStore, make_event


def test_event_store_survives_concurrent_reads_and_writes(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")

    def writer(index: int) -> None:
        store.insert(make_event("cam-demo", "station-a", "active", float(index + 1)))

    def reader() -> None:
        rows = store.all_events()
        for row in rows:
            assert row["duration_s"] is not None
            assert row["station_id"] == "station-a"
        store.recent(20)
        store.summary(["station-a"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(writer, index) for index in range(40)]
        futures += [pool.submit(reader) for _ in range(40)]
        for future in futures:
            future.result()

    assert len(store.all_events()) == 40
    store.close()
