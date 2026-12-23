from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from taktview.config import DetectorConfig
from taktview.detector import OnnxDetector, resolve_providers


class FakeSession:
    def get_inputs(self) -> list[SimpleNamespace]:
        return [SimpleNamespace(name="images", shape=[1, 3, 32, 32])]

    def run(self, _outputs: object, _feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        boxes = np.array([[0.1, 0.1, 0.3, 0.4]], dtype=np.float32)
        scores = np.array([0.91], dtype=np.float32)
        labels = np.array([0], dtype=np.int64)
        return [boxes, scores, labels]


def test_rfdetr_preset_rejects_pml_variants() -> None:
    with pytest.raises(ValidationError, match="PML 1.0"):
        DetectorConfig(backend="rfdetr", variant="atto", onnx_path="models/detector.onnx")
    with pytest.raises(ValidationError, match="nano, small, medium, or large"):
        DetectorConfig(backend="onnx", preset="rfdetr", variant="xlarge")


def test_rfdetr_allowed_variants_and_backend_alias() -> None:
    cfg = DetectorConfig(backend="rfdetr", variant="nano", onnx_path="models/rfdetr-nano.onnx")
    assert cfg.preset == "rfdetr"
    assert cfg.variant == "nano"
    dfine = DetectorConfig(backend="dfine", onnx_path="models/dfine.onnx")
    assert dfine.preset == "dfine"
    rtdetr = DetectorConfig(backend="rtdetr", provider="cuda")
    assert rtdetr.preset == "rtdetr"


def test_missing_weights_message_names_apache_presets(tmp_path: Path) -> None:
    config = DetectorConfig(
        backend="onnx",
        preset="dfine",
        onnx_path=str(tmp_path / "missing.onnx"),
    )
    with pytest.raises(FileNotFoundError, match="D-FINE"):
        OnnxDetector(config)


def test_mocked_onnx_inference_decodes_person() -> None:
    config = DetectorConfig(backend="onnx", preset="rtdetr", confidence=0.45)
    detector = OnnxDetector(config, session=FakeSession())
    frame = np.zeros((32, 32, 3), dtype=np.uint8)
    detections = detector.detect(frame, 0.0)
    assert len(detections) == 1
    assert detections[0].label == "person"


def test_resolve_providers_falls_back_to_cpu() -> None:
    providers = resolve_providers("cpu")
    assert providers == ["CPUExecutionProvider"]
    cuda = resolve_providers("cuda")
    assert "CPUExecutionProvider" in cuda
