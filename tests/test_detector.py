from pathlib import Path

import numpy as np
import pytest

from taktview.config import DetectorConfig
from taktview.detector import (
    MockDetector,
    OnnxDetector,
    decode_onnx_outputs,
    preprocess_frame,
    sha256_file,
    verify_sha256,
)
from taktview.synthetic import render_frame, scene_detections


def test_mock_detector_emits_person_and_phone() -> None:
    detector = MockDetector()
    frame = render_frame(0.0)
    early = detector.detect(frame, 0.0)
    assert any(det.label == "person" for det in early)
    phone_phase = detector.detect(frame, 30.0)
    assert any(det.label == "cell phone" for det in phone_phase)


def test_scene_detections_match_absent_window() -> None:
    detections = scene_detections(19.0, ["station-a"])
    assert detections == []


def test_preprocess_frame_nchw_rgb_normalized() -> None:
    frame = np.zeros((40, 80, 3), dtype=np.uint8)
    frame[:, :] = (0, 0, 255)  # BGR red
    blob = preprocess_frame(frame, 16, 8)
    assert blob.shape == (1, 3, 8, 16)
    assert blob.dtype == np.float32
    assert blob.max() <= 1.0
    # Red channel should dominate after BGR→RGB.
    assert float(blob[0, 0].mean()) > 0.9
    assert float(blob[0, 2].mean()) < 0.1


def test_preprocess_rejects_non_bgr() -> None:
    with pytest.raises(ValueError, match="BGR"):
        preprocess_frame(np.zeros((8, 8), dtype=np.uint8), 8, 8)


def test_decode_packed_onnx_layout() -> None:
    boxes = np.array([[0.1, 0.1, 0.3, 0.4], [0.5, 0.5, 0.6, 0.7]], dtype=np.float32)
    scores = np.array([0.9, 0.8], dtype=np.float32)
    labels = np.array([0, 67], dtype=np.int64)
    detections = decode_onnx_outputs([boxes, scores, labels], {0}, {67}, 0.45)
    assert [d.label for d in detections] == ["person", "cell phone"]


def test_decode_detr_layout() -> None:
    logits = np.full((1, 2, 80), -8.0, dtype=np.float32)
    logits[0, 0, 0] = 6.0
    logits[0, 1, 67] = 6.0
    boxes = np.array([[[0.3, 0.4, 0.2, 0.3], [0.7, 0.6, 0.1, 0.1]]], dtype=np.float32)
    detections = decode_onnx_outputs([logits, boxes], {0}, {67}, 0.45)
    labels = {d.label for d in detections}
    assert labels == {"person", "cell phone"}


def test_decode_detr_boxes_first() -> None:
    logits = np.full((1, 1, 80), -8.0, dtype=np.float32)
    logits[0, 0, 0] = 6.0
    boxes = np.array([[[0.3, 0.4, 0.2, 0.3]]], dtype=np.float32)
    detections = decode_onnx_outputs([boxes, logits], {0}, {67}, 0.45)
    assert detections[0].label == "person"


def test_decode_yolox_anchor_free_layout() -> None:
    row = np.zeros((85,), dtype=np.float32)
    row[0:4] = [0.30, 0.40, 0.20, 0.30]
    row[4] = 0.95
    row[5 + 0] = 0.90
    packed = row.reshape(1, 1, 85)
    detections = decode_onnx_outputs([packed], {0}, {67}, 0.45, input_size=(640, 640))
    assert len(detections) == 1
    assert detections[0].label == "person"
    x1, y1, x2, y2 = detections[0].bbox
    assert x1 == pytest.approx(0.20)
    assert y2 == pytest.approx(0.55)


def test_decode_concat_rows() -> None:
    rows = np.array(
        [[[0.1, 0.1, 0.2, 0.3, 0.9, 0], [0.4, 0.4, 0.5, 0.5, 0.2, 67]]], dtype=np.float32
    )
    detections = decode_onnx_outputs([rows], {0}, {67}, 0.45)
    assert [d.label for d in detections] == ["person"]


def test_decode_rejects_unknown_contract() -> None:
    with pytest.raises(ValueError, match="unrecognized ONNX output layout"):
        decode_onnx_outputs([np.zeros((2, 2), dtype=np.float32)], {0}, {67}, 0.45)


def test_missing_onnx_model_message(tmp_path: Path) -> None:
    config = DetectorConfig(backend="onnx", onnx_path=str(tmp_path / "missing.onnx"))
    with pytest.raises(FileNotFoundError, match="Apache-2.0"):
        OnnxDetector(config)


def test_sha256_mismatch_blocks_onnx_load(tmp_path: Path) -> None:
    path = tmp_path / "model.onnx"
    path.write_bytes(b"abc")
    config = DetectorConfig(
        backend="onnx",
        onnx_path=str(path),
        onnx_sha256="00" * 32,
    )
    with pytest.raises(ValueError, match="no license manifest|SHA-256 mismatch"):
        OnnxDetector(config)


def test_sha256_slot(tmp_path: Path) -> None:
    path = tmp_path / "model.onnx"
    path.write_bytes(b"abc")
    verify_sha256(path, "")
    digest = sha256_file(path)
    verify_sha256(path, digest)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_sha256(path, "00" * 32)
