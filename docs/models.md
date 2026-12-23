# Detector models

Taktview talks to detectors through a small interface. MVP v0.1 ships three backends:

| Backend | Use |
| --- | --- |
| `mock` / `demo` | Deterministic scripted `person` and `cell phone` detections aligned with the built-in synthetic stream. Default. No weights. |
| `motion` | OpenCV MOG2 blob baseline. Useful as a camera sanity check. Does not classify phones. |
| `onnx` | ONNX Runtime session for an Apache-2.0 COCO detector. |

## Allowed ONNX families

Use exports from Apache-2.0 projects only:

- **RF-DETR** Nano, Small, Medium, Large (Roboflow, Apache-2.0)
- **D-FINE**
- **RT-DETR** (Apache-2.0 implementations / exports)

**Do not bundle or download** RF-DETR Atto / Femto / Pico / XL / 2XL. Those checkpoints are published under PML 1.0, not Apache-2.0.

**Do not use Ultralytics YOLOv5 / YOLOv8 / YOLOv11 / YOLO26** or the `ultralytics` package. Those weights and that library are AGPL-3.0.

## Export sketch (RF-DETR Nano)

Follow the upstream RF-DETR export docs for the version you install. A typical flow is:

1. Create a separate virtualenv for export tools. Do not add AGPL packages to the Taktview runtime image.
2. Export an ONNX graph with a fixed input size (for example 1x3x640x640).
3. Copy the file to `models/detector.onnx`.
4. Compute a checksum: `sha256sum models/detector.onnx`.
5. Set in config:

```yaml
detector:
  backend: onnx
  onnx_path: models/detector.onnx
  onnx_sha256: "<hex digest>"
  person_class_ids: [0]
  phone_class_ids: [67]
```

Class ids follow the COCO mapping used by the export (`person` = 0, `cell phone` = 67 in the common 80-class layout). If your export uses a different head, override the id lists.

Taktview accepts DETR-style `(pred_logits, pred_boxes)` outputs, packed `(boxes, scores, labels)` tensors, and concatenated `[x1, y1, x2, y2, score, class]` rows. If a new export layout appears, extend `decode_onnx_outputs` rather than switching to an AGPL runtime.

D-FINE and RT-DETR ONNX exports follow the same drop-in path once the graph matches one of those layouts.

## Optional object-encoder slot

The object counter defaults to the built-in OpenCV matcher. You can later point `object_counter.backend: onnx` at an Apache-2.0 image encoder such as DINOv2, MobileNet, or CLIP exported to ONNX. Set `object_counter.onnx_path` and `object_counter.onnx_sha256`. Do not commit the weights. Do not use AGPL packages for this slot.

## Verification

Taktview checks `onnx_sha256` when the value is non-empty and refuses to start the ONNX backend on mismatch. Leave the field empty only for local experiments.
