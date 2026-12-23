import numpy as np

from taktview.detector import MockDetector, decode_onnx_outputs, verify_sha256
from taktview.synthetic import render_frame, scene_detections


def test_mock_detector_emits_person_and_phone() -> None:
    detector = MockDetector()
    frame = render_frame(0.0)
    early = detector.detect(frame, 0.0)
    assert any(det.label == "person" for det in early)
    phone_phase = detector.detect(frame, 30.0)
    assert any(det.label == "cell phone" for det in phone_phase)


def test_scene_detections_match_absent_window() -> None:
    detections = scene_detections(20.0, ["station-a"])
    assert detections == []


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


def test_sha256_slot(tmp_path) -> None:
    path = tmp_path / "model.onnx"
    path.write_bytes(b"abc")
    verify_sha256(path, "")
    try:
        verify_sha256(path, "00" * 32)
        raise AssertionError("expected mismatch")
    except ValueError as exc:
        assert "SHA-256 mismatch" in str(exc)
