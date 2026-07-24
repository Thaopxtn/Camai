# Feature matrix from the supplied PDF

The PDF was reviewed as text and as nine rendered pages. CamAI copies the product workflows, not the original brand assets or exact visual styling.

| PDF capability | CamAI V2 implementation | Status |
|---|---|---|
| Multi-camera monitoring | Authenticated WebRTC/MSE grid through go2rtc, layouts 1/4/9/16/25/36/64 | Implemented in V2 UI |
| Automatic NVR inventory | Dahua/KBVision/Vantech channel-title discovery and Hikvision ISAPI discovery through Digest Auth | Implemented and verified on the supplied 64-channel NVR |
| Real-time person/vehicle analysis | Per-camera worker supervisor, Ultralytics detector and selectable tracker | Implemented adapter; production weights required |
| Metadata-only smart storage | PostgreSQL event, vehicle, plate, snapshot, embedding metadata and playback reference | Implemented |
| Event-linked recorder playback | Server-side Dahua/Hikvision time URL generation and ephemeral go2rtc registration | Implemented |
| Search by time/event/object | Indexed event API and filters for plate, time, camera, vehicle class/color/province/watchlist | Implemented |
| License plate recognition | Perspective correction, OCR adapter, Vietnamese normalization/validation and confidence fusion | Implemented adapter; benchmark required |
| Face recognition from multiple angles | Consent-gated identity schema and image/vector search extension point | Feature-gated; no unlicensed biometric model bundled |
| Track people and vehicles | ByteTrack, BoT-SORT and DeepSORT adapter with track/trajectory fields | Implemented adapter |
| Register vehicle/person identity | Identity and watchlist workflow, audit trail, RBAC | Vehicle workflow implemented; face gated |
| Trace across cameras | Plate/time/camera search and event timeline; embedding field reserved for re-identification | Implemented foundation |
| Low hardware / edge deployment | CPU, CUDA, ONNX, OpenVINO and TensorRT configuration profiles | Implemented deployment profiles |
| 4 to 64 camera sizing | Capacity guide, frame skipping, substream inference and per-camera isolation | Documented and configurable |

## Important accuracy boundary

Generic YOLO11 weights detect common vehicle/person classes but do not provide a production Vietnamese plate, helmet, or face model. Those features require licensed/custom weights and a site-specific dataset. The platform never presents synthetic accuracy figures as measured results.
