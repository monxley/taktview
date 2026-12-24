# Pro training and export scaffold

This folder is a **local** training/export contract for optional Pro models. It does not train a network, download weights, or upload data.

## Scope

Target classes:

- `helmet`
- `safety_vest`
- `forklift`

Deployment targets:

- Jetson Orin Nano Super 8 GB
- Intel N100 mini-PC (CPU / OpenVINO export path)

## Allowed model families

Use Apache-2.0 or MIT detector families only:

- RF-DETR Nano, Small, Medium, Large
- D-FINE
- RT-DETR

## Rejected families

- Ultralytics YOLO and the `ultralytics` package (AGPL-3.0)
- RF-DETR Atto / Femto / Pico / XL / 2XL (PML 1.0)

`validate_training_config.py` enforces those rules.

## Files

| File | Role |
| --- | --- |
| `dataset_spec.yaml` | COCO class list and local path placeholders |
| `train_config.example.yaml` | Example RF-DETR Nano export config |
| `validate_training_config.py` | License and class checker |

## Validate a config

```bash
python scripts/training/validate_training_config.py scripts/training/train_config.example.yaml
```

## What this scaffold does not do

- It does not bundle `.onnx`, `.pt`, `.pth`, or TensorRT engines.
- It does not publish accuracy, mAP, or FPS numbers.
- It does not upload datasets or checkpoints to a cloud service.
- It does not add face recognition or employee identifiers.

Train on a workstation you control. Keep footage and labels on that machine. After a successful local export, point the Taktview ONNX detector at the file and set `onnx_sha256`. See [docs/models.md](../../docs/models.md).
