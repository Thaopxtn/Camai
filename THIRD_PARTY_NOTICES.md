# Third-party notices

## Ultralytics YOLO26-S

The root MVP uses `ultralytics==8.4.110` with the official
`yolo26s.pt` weights for live vehicle detection.

- Project: https://github.com/ultralytics/ultralytics
- Documentation: https://docs.ultralytics.com/models/yolo26/
- Runtime package: `ultralytics==8.4.110`
- Default weights: `yolo26s.pt`
- Deployment license: a commercial Ultralytics license, confirmed as
  purchased by the CamAI operator. The agreement, license documents,
  and credentials are not stored in this repository.

The weights are downloaded at runtime to the ignored `model-cache/`
directory and are not committed to this repository. Anyone deploying a
separate copy must hold suitable Ultralytics rights or comply with the
applicable open-source license.

## Legacy YOLOX-S rollback adapter

The Apache-2.0 YOLOX-S adapter remains in the source temporarily for a
controlled rollback and benchmark comparison. It is not selected by the
root MVP configuration after the Ultralytics migration.
