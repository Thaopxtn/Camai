# Capacity guide

Sizing depends on scene density, input resolution, inference FPS, model size and accelerator. Benchmark with the real cameras before procurement.

| Camera count | Recommended inference | Typical deployment shape |
|---:|---|---|
| 4–8 | YOLO11n/s, 3–8 AI FPS | Modern 8-core CPU or entry NVIDIA GPU |
| 9–16 | YOLO11s/m, substreams, 3–6 AI FPS | One 12–16 GB GPU and isolated workers |
| 17–32 | TensorRT/ONNX, frame skipping, batching by GPU | One or two 16–24 GB GPUs |
| 33–64 | Multiple AI nodes, camera affinity and failover | Two or more GPUs plus dedicated PostgreSQL |

Use main streams for evidence and NVR playback. Use calibrated substreams for detection unless plate pixels are insufficient. The worker keeps only the newest frame, so latency stays bounded under overload instead of building an ever-growing queue.

Measure p50/p95 inference latency, decoded FPS, dropped frames, GPU memory, OCR acceptance rate, NVR playback startup time and event-ingest lag. No accuracy or capacity number in this repository is a substitute for a site acceptance test.
