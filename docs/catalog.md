# Object catalog (v0.5)

This note covers the standalone embedding catalog in `taktview.part_catalog`. It is separate from the existing photo catalog in `taktview.catalog`. No encoder weights ship with this repository. This document does not claim plant accuracy.

The runtime stays local-first. `privacy_mode` remains on. Dataset collection is off until an operator opts in.

## Enrollment and matching

`EmbeddingMatcher` stores one or more L2-normalized reference vectors per SKU. A query matches the SKU whose nearest reference has the highest cosine similarity, if that score meets `similarity_threshold`. Extra angles are extra enrollments of the same SKU.

```python
from taktview.part_catalog import EmbeddingMatcher, l2_normalize
import numpy as np

matcher = EmbeddingMatcher(similarity_threshold=0.80, duplicate_window_s=1.5)
matcher.enroll("sku-bracket", l2_normalize(np.array([1.0, 0.0, 0.0], dtype=np.float32)))
matcher.enroll("sku-bracket", l2_normalize(np.array([0.9, 0.1, 0.0], dtype=np.float32)))
hit = matcher.match(query_vector, timestamp=12.0)
```

A second match of the same SKU inside `duplicate_window_s` is marked `suppressed` and is not counted.

`OnnxEmbeddingBackend` loads an operator-supplied DINOv2- or MobileNet-style ONNX file. `onnxruntime` is imported only when that backend is constructed, so vector matching still runs if the extra runtime is absent. Config checks refuse known AGPL-3.0 / PML-1.0 names such as `ultralytics`, `yolov*`, and `rf-detr-atto` / `femto` / `pico` / `xl` / `2xl`.

## Consent-gated local collection

`LocalDatasetCollector` defaults to `enabled=False` and `acknowledged_local_only=False`. Writes fail closed unless **both** flags are true. The collector writes only to a local directory, rejects remote URLs, never uploads, and stores JSONL metadata with optional `station_id`, `sku`, `label`, and `timestamp` only. Face, person-id, and other biometric fields are rejected.

```python
from taktview.part_catalog import LocalDatasetCollector

collector = LocalDatasetCollector(
    "data/local-dataset",
    enabled=True,
    acknowledged_local_only=True,
    max_files=500,
    max_bytes=20_000_000,
    max_age_days=14,
)
collector.write(crop_bytes, {"station_id": "station-a", "sku": "sku-bracket", "label": "ok"})
```

Retention deletes the oldest samples first when `max_files`, `max_bytes`, or `max_age_days` is exceeded.

## 20–50 cycle evaluation

Label 20–50 real cycles in JSONL. Each line needs the true `sku`. Provide either `predicted_sku` / `count_pred`, or a `query` vector so the fixture matcher can score the cycle.

```bash
python scripts/eval_catalog.py --manifest path/to/cycles.jsonl
python scripts/eval_catalog.py --manifest path/to/cycles.jsonl --json
```

Offline tests use a deterministic synthetic fixture (no weights):

```bash
python scripts/eval_catalog.py --synthetic --cycles 25 --json
```

The CLI prints precision, recall, F1, and count MAE from the supplied labels. Treat those numbers as measurements of that manifest only.

## Короткая справка

Каталог `taktview.part_catalog` сравнивает эмбеддинги деталей по косинусу и поддерживает несколько ракурсов на SKU. Сбор датасета выключен по умолчанию и пишет только локально после явного согласия. Оценка — 20–50 размеченных циклов через `scripts/eval_catalog.py`. Веса моделей в репозиторий не входят.
