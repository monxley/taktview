# Detector models

Taktview talks to detectors through a small interface. The Apache-2.0 runtime ships four backends:

| Backend | Use |
| --- | --- |
| `mock` / `demo` | Deterministic scripted `person` and `cell phone` detections aligned with the built-in synthetic stream. Default. No weights. |
| `motion` | OpenCV MOG2 blob baseline. Useful as a camera sanity check. Does not classify phones. |
| `onnx` | ONNX Runtime session for an Apache-2.0 COCO detector. |
| `rfdetr` / `dfine` / `rtdetr` | Same ONNX adapter with a named preset. |

## Allowed ONNX families

Use exports from Apache-2.0 projects only:

- **RF-DETR** Nano, Small, Medium, Large (Roboflow, Apache-2.0)
- **D-FINE**
- **RT-DETR** (Apache-2.0 implementations / exports)

**Do not bundle or download** RF-DETR Atto / Femto / Pico / XL / 2XL. Those checkpoints are published under PML 1.0, not Apache-2.0. Taktview rejects those variant names in config.

**Do not use Ultralytics YOLOv5 / YOLOv8 / YOLOv11 / YOLO26** or the `ultralytics` package. Those weights and that library are AGPL-3.0.

No `.onnx` weights are committed to this repository.

## Config

```yaml
detector:
  backend: rfdetr          # or onnx / dfine / rtdetr
  preset: rfdetr
  variant: nano            # nano | small | medium | large
  provider: cpu            # cpu | openvino | cuda
  onnx_path: models/detector.onnx
  onnx_sha256: "<hex digest>"
  person_class_ids: [0]
  phone_class_ids: [67]
```

If the weights file is missing, Taktview logs a clear error and falls back to the mock detector so the dashboard stays up.

## License and integrity guard

Before ONNX Runtime opens any detector or encoder, Taktview requires a sidecar manifest next to the weights file:

```json
{
  "name": "rfdetr-nano",
  "license": "Apache-2.0",
  "sha256": "<hex digest>",
  "family": "rfdetr",
  "variant": "nano"
}
```

Accepted sidecar names include `detector.onnx.manifest.json` and `detector.manifest.yaml`. You can also set `detector.onnx_manifest` or `object_counter.onnx_manifest`.

The loader refuses the model when:

- the manifest is missing
- the license is AGPL, GPL, PML-1.0, or otherwise not on the Apache-2.0 / MIT / BSD allow-list
- the family or name is Ultralytics / YOLO
- the RF-DETR variant is Atto, Femto, Pico, XL, or 2XL
- the SHA-256 does not match the file

This check is fail-closed. A missing or mismatched checksum does not load the graph.

## Runtime providers

| `provider` | ONNX Runtime target | Typical host |
| --- | --- | --- |
| `cpu` | `CPUExecutionProvider` | Intel N100 / N150 mini-PC |
| `openvino` | `OpenVINOExecutionProvider`, then CPU | Intel N100 / N150 with OpenVINO |
| `cuda` | `CUDAExecutionProvider`, then CPU | GPU server or Jetson with a CUDA build |

If the requested provider is not installed, Taktview falls back to CPU and keeps running.

## Hardware tiers

These are deployment classes, not measurements from this repository.

| Tier | Role |
| --- | --- |
| Intel N100 / N150 mini-PC | 1–2 cameras, CPU or OpenVINO, demo and pilot cells |
| Jetson Orin Nano Super 8 GB | Edge cell with a local accelerator build of ONNX Runtime |
| GPU server | Several cameras, CUDA provider, larger RF-DETR / D-FINE / RT-DETR exports |

## Export sketch (RF-DETR Nano)

Follow the upstream RF-DETR export docs for the version you install. A typical flow is:

1. Create a separate virtualenv for export tools. Do not add AGPL packages to the Taktview runtime image.
2. Export an ONNX graph with a fixed input size (for example 1x3x640x640).
3. Copy the file to `models/detector.onnx`.
4. Compute a checksum: `sha256sum models/detector.onnx`.
5. Write the sidecar manifest with `license` and `sha256`.
6. Set `backend`, `preset`, `variant`, `provider`, `onnx_path`, and `onnx_sha256`.

Class ids follow the COCO mapping used by the export (`person` = 0, `cell phone` = 67 in the common 80-class layout). If your export uses a different head, override the id lists.

Taktview accepts DETR-style `(pred_logits, pred_boxes)` outputs, packed `(boxes, scores, labels)` tensors, and concatenated `[x1, y1, x2, y2, score, class]` rows. If a new export layout appears, extend `decode_onnx_outputs` rather than switching to an AGPL runtime.

D-FINE and RT-DETR ONNX exports follow the same drop-in path once the graph matches one of those layouts.

## Optional object-encoder slot

The object counter defaults to the built-in OpenCV matcher. You can later point `object_counter.backend: onnx` at an Apache-2.0 image encoder such as DINOv2, MobileNet, or CLIP exported to ONNX. Set `object_counter.onnx_path` and `object_counter.onnx_sha256`. Do not commit the weights. Do not use AGPL packages for this slot.

## Verification

Taktview always checks the manifest SHA-256 and refuses to start the ONNX backend on mismatch. If `onnx_sha256` is also set, it must match both the file and the manifest.
