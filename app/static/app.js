const state = {
  limit: 24,
  offset: 0,
  total: 0,
  pollTimer: null,
  trackingSockets: new Map(),
  cameras: [],
};
const TRACKING_MAX_SOURCE_AGE_SECONDS = 0.75;


const elements = {
  aiToggle: document.querySelector("#ai-toggle"),
  aiStateTitle: document.querySelector("#ai-state-title"),
  aiStateCopy: document.querySelector("#ai-state-copy"),
  cameraDetail: document.querySelector("#camera-detail"),
  cameraStat: document.querySelector("#camera-stat"),
  clearFilter: document.querySelector("#clear-filter"),
  currentDate: document.querySelector("#current-date"),
  currentTime: document.querySelector("#current-time"),
  dateFrom: document.querySelector("#date-from"),
  dateTo: document.querySelector("#date-to"),
  emptyState: document.querySelector("#empty-state"),
  eventGrid: document.querySelector("#event-grid"),
  eventsMetric: document.querySelector("#events-metric"),
  framesMetric: document.querySelector("#frames-metric"),
  camerasContainer: document.querySelector("#cameras-container"),
  addCameraBtn: document.querySelector("#add-camera-btn"),
  cameraModal: document.querySelector("#camera-modal"),
  cameraForm: document.querySelector("#camera-form"),
  rtspInputGroup: document.querySelector("#rtsp-input-group"),
  uploadInputGroup: document.querySelector("#upload-input-group"),
  nvrInputGroup: document.querySelector("#nvr-input-group"),
  rtspUrlInput: document.querySelector("#rtsp_url_input"),
  videoFileInput: document.querySelector("#video_file_input"),
  cameraNvrSelect: document.querySelector("#camera_nvr_select"),
  cameraChannelSelect: document.querySelector("#camera_channel_select"),
  scanNvrChannelsBtn: document.querySelector("#scan-nvr-channels-btn"),
  manageNvrBtn: document.querySelector("#manage-nvr-btn"),
  nvrModal: document.querySelector("#nvr-modal"),
  nvrFormModal: document.querySelector("#nvr-form-modal"),
  nvrForm: document.querySelector("#nvr-form"),
  nvrList: document.querySelector("#nvr-list"),
  addNvrBtn: document.querySelector("#add-nvr-btn"),
  submitBtn: document.querySelector("#camera-submit-btn"),
  cameraFilter: document.querySelector("#camera-filter"),
  vehicleTypeFilter: document.querySelector("#vehicle-type-filter"),
  nextPage: document.querySelector("#next-page"),
  pageLabel: document.querySelector("#page-label"),
  previousPage: document.querySelector("#previous-page"),
  refreshButton: document.querySelector("#refresh-button"),
  resultCount: document.querySelector("#result-count"),
  searchInput: document.querySelector("#search-input"),
  sideStatusCopy: document.querySelector("#side-status-copy"),
  sideStatusDot: document.querySelector("#side-status-dot"),
  sideStatusTitle: document.querySelector("#side-status-title"),
  todayStat: document.querySelector("#today-stat"),
  toast: document.querySelector("#toast"),
  totalStat: document.querySelector("#total-stat"),
  uniqueStat: document.querySelector("#unique-stat"),
  uploadButton: document.querySelector("#upload-button"),
  uploadInput: document.querySelector("#upload-input"),
  speedMetric: document.querySelector("#speed-metric"),
};

const icons = {
  clock: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2Zm1 5v4.6l3.2 2-.9 1.5L11 12.5V7h2Z" /></svg>',
  location: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a8 8 0 0 0-8 8c0 5.7 8 12 8 12s8-6.3 8-12a8 8 0 0 0-8-8Zm0 11.2A3.2 3.2 0 1 1 12 6a3.2 3.2 0 0 1 0 6.4Z" /></svg>',
  upload: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 7 8h3v5h4V8h3l-5-5ZM5 12H3v7a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7h-2v7H5v-7Z" /></svg>',
};

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;",
  })[character]);
}

async function request(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message = `Lỗi HTTP ${response.status}`;
    try {
      const data = await response.json();
      message = data.detail || message;
    } catch (_) { /* keep the status message */ }
    throw new Error(message);
  }
  return response.json();
}

function showToast(message, isError = false) {
  elements.toast.textContent = message;
  elements.toast.classList.toggle("error", isError);
  elements.toast.classList.add("show");
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => elements.toast.classList.remove("show"), 4200);
}

function updateClock() {
  const now = new Date();
  elements.currentTime.textContent = now.toLocaleTimeString("vi-VN", { hour12: false });
  elements.currentDate.textContent = now.toLocaleDateString("vi-VN", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
}

function formatDateTime(isoDate) {
  if (!isoDate) return "Không xác định";
  const date = new Date(isoDate);
  return date.toLocaleString("vi-VN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

function eventCard(event) {
  const confidence = Math.round(Number(event.ocr_confidence || 0) * 100);
  return `
    <article class="event-card">
      <div class="event-scene">
        <img src="${escapeHtml(event.image_path)}" alt="Ảnh phương tiện biển ${escapeHtml(event.display_plate)}" loading="lazy" />
        <span class="confidence-badge">AI ${confidence}%</span>
      </div>
      <div class="event-body">
        <div class="plate-row">
          <img class="plate-thumb" src="${escapeHtml(event.plate_image_path)}" alt="Biển số ${escapeHtml(event.display_plate)}" loading="lazy" />
          <div class="plate-copy"><strong>${escapeHtml(event.display_plate)}</strong><span>${escapeHtml(event.vehicle_type)}</span></div>
        </div>
        <div class="event-meta">
          <span>${icons.clock}<i>${escapeHtml(formatDateTime(event.captured_at))}</i></span>
          <span>${icons.location}<i>${escapeHtml(event.location)}</i></span>
        </div>
      </div>
    </article>`;
}

function filterQuery() {
  const parameters = new URLSearchParams({
    limit: String(state.limit),
    offset: String(state.offset),
  });
  if (elements.searchInput.value.trim()) parameters.set("search", elements.searchInput.value.trim());
  if (elements.dateFrom.value) parameters.set("date_from", new Date(`${elements.dateFrom.value}T00:00:00`).toISOString());
  if (elements.dateTo.value) parameters.set("date_to", new Date(`${elements.dateTo.value}T23:59:59.999`).toISOString());
  if (elements.cameraFilter.value) parameters.set("camera", elements.cameraFilter.value);
  if (elements.vehicleTypeFilter.value) parameters.set("vehicle_type", elements.vehicleTypeFilter.value);
  return parameters;
}

async function loadEvents() {
  const data = await request(`/api/events?${filterQuery()}`);
  state.total = data.total;
  elements.resultCount.textContent = `${data.total.toLocaleString("vi-VN")} kết quả`;
  const newHtml = data.items.map(eventCard).join("");
  if (elements.eventGrid._lastHtml !== newHtml) {
    elements.eventGrid.innerHTML = newHtml;
    elements.eventGrid._lastHtml = newHtml;
  }
  elements.eventGrid.hidden = data.items.length === 0;
  elements.emptyState.hidden = data.items.length !== 0;
  const page = Math.floor(state.offset / state.limit) + 1;
  const pages = Math.max(1, Math.ceil(data.total / state.limit));
  elements.pageLabel.textContent = `Trang ${page} / ${pages}`;
  elements.previousPage.disabled = state.offset === 0;
  elements.nextPage.disabled = state.offset + state.limit >= data.total;
}

function renderRecognition(recognitionMap, go2rtcOnline = true) {
  const workers = Object.values(recognitionMap || {});
  const enabled = workers.some(w => w.enabled);
  const connected = workers.some(w => w.stream_connected);
  let frames = 0, events = 0;
  let modelError = null, lastError = null;
  let allReady = workers.length > 0;
  let maxLatency = 0;
  
  workers.forEach(w => {
    frames += Number(w.frames_processed || 0);
    events += Number(w.events_created || 0);
    if (w.ai_latency_ms > maxLatency) maxLatency = w.ai_latency_ms;
    if (w.model_error) modelError = w.model_error;
    if (w.last_error) lastError = w.last_error;
    if (!w.model_ready) allReady = false;
  });

  elements.aiToggle.checked = enabled;
  elements.framesMetric.textContent = frames.toLocaleString("vi-VN");
  elements.eventsMetric.textContent = events.toLocaleString("vi-VN");
  elements.speedMetric.textContent = maxLatency > 0 ? `${Math.round(maxLatency)} ms` : "--";

  elements.sideStatusDot.className = "status-dot";
  if (!go2rtcOnline) {
    elements.cameraStat.textContent = "Mất kết nối";
    elements.cameraDetail.textContent = "go2rtc chưa sẵn sàng";
    elements.aiStateTitle.textContent = "Đang chờ luồng camera";
    elements.aiStateCopy.textContent = lastError || "Kiểm tra NVR và dịch vụ go2rtc.";
    elements.sideStatusDot.classList.add("error");
    elements.sideStatusTitle.textContent = "Ngoại tuyến";
    elements.sideStatusCopy.textContent = "Không kết nối được go2rtc";
    return;
  }

  elements.cameraStat.textContent = connected ? "Đang hoạt động" : "WebRTC sẵn sàng";
  elements.cameraDetail.textContent = connected ? "RTSP + AI đã kết nối" : "go2rtc đang trực tuyến";
  elements.sideStatusDot.classList.add("online");
  elements.sideStatusTitle.textContent = "Hệ thống trực tuyến";
  elements.sideStatusCopy.textContent = connected ? "AI đang phân tích" : "WebRTC đã sẵn sàng";

  if (!enabled) {
    elements.aiStateTitle.textContent = "Nhận diện đang tạm dừng";
    elements.aiStateCopy.textContent = "Bật công tắc để tiếp tục phân tích luồng camera.";
  } else if (modelError || lastError) {
    elements.aiStateTitle.textContent = "AI đang tự khôi phục";
    elements.aiStateCopy.textContent = modelError || lastError;
  } else if (!allReady) {
    elements.aiStateTitle.textContent = "Đang tải mô hình ONNX";
    elements.aiStateCopy.textContent = "Lần đầu có thể mất vài phút; quá trình chỉ diễn ra một lần.";
  } else if (connected) {
    elements.aiStateTitle.textContent = "Đang nhận diện biển số";
    elements.aiStateCopy.textContent = "FastALPR đang phân tích luồng chính và tự loại sự kiện trùng.";
  } else {
    elements.aiStateTitle.textContent = "Đang kết nối RTSP";
    elements.aiStateCopy.textContent = "Hệ thống sẽ tự thử lại nếu đường truyền NVR gián đoạn.";
  }
}

async function loadStats() {
  const [stats, health] = await Promise.all([request("/api/stats"), request("/api/health")]);
  elements.todayStat.textContent = Number(stats.today).toLocaleString("vi-VN");
  elements.uniqueStat.textContent = Number(stats.unique_plates).toLocaleString("vi-VN");
  elements.totalStat.textContent = Number(stats.total).toLocaleString("vi-VN");
  renderRecognition(stats.recognition, health.go2rtc_online);
}

function animateTrackingOverlay(cameraId) {
  const connection = state.trackingSockets.get(cameraId);
  const container = document.getElementById(`tracking-${cameraId}`);
  if (!connection || connection.closed || !container) return;

  const elapsedSeconds = Math.max(
    0,
    (performance.now() - connection.packetReceivedAt) / 1000,
  );
  const maxPredictionSeconds = (
    connection.videoLeadSeconds + TRACKING_MAX_SOURCE_AGE_SECONDS
  );
  const predictionSeconds = Math.min(
    maxPredictionSeconds,
    connection.videoLeadSeconds + connection.sourceAgeSeconds + elapsedSeconds,
  );
  container.querySelectorAll(".tracking-box").forEach((box) => {
    const velocityX = Number(box.dataset.velocityX || 0);
    const velocityY = Number(box.dataset.velocityY || 0);
    const scale = Number(box.dataset.scale || 1);
    box.style.transform = `translate(${velocityX * scale * predictionSeconds}px, ${velocityY * scale * predictionSeconds}px)`;
  });

  connection.animationFrame = null;
  if (predictionSeconds < maxPredictionSeconds) {
    connection.animationFrame = window.requestAnimationFrame(
      () => animateTrackingOverlay(cameraId),
    );
  }
}

function scheduleTrackingAnimation(cameraId) {
  const connection = state.trackingSockets.get(cameraId);
  if (!connection) return;
  if (connection.animationFrame !== null) {
    window.cancelAnimationFrame(connection.animationFrame);
  }
  connection.animationFrame = window.requestAnimationFrame(
    () => animateTrackingOverlay(cameraId),
  );
}

function clearTrackingOverlay(cameraId, message = "Đang chờ dữ liệu AI") {
  const container = document.getElementById(`tracking-${cameraId}`);
  if (!container) return;
  const connection = state.trackingSockets.get(cameraId);
  if (connection && connection.animationFrame !== null) {
    window.cancelAnimationFrame(connection.animationFrame);
    connection.animationFrame = null;
  }
  connection?.motion.clear();
  container.querySelectorAll(".tracking-box").forEach((box) => box.remove());
  const summary = container.querySelector(".tracking-summary");
  if (summary) {
    summary.textContent = message;
    summary.classList.add("is-idle");
  }
  const metrics = document.getElementById(`tracking-fps-${cameraId}`);
  if (metrics) metrics.innerHTML = "";
}

function renderVehicleTracking(cameraId, data) {
  const container = document.getElementById(`tracking-${cameraId}`);
  if (!container) return;

  const connection = state.trackingSockets.get(cameraId);
  const sourceWidth = Number(data.width);
  const sourceHeight = Number(data.height);
  const objects = Array.isArray(data.objects) ? data.objects : [];
  if (sourceWidth <= 0 || sourceHeight <= 0) {
    clearTrackingOverlay(cameraId, "Camera chưa có dữ liệu tracking");
    return;
  }

  const displayWidth = container.clientWidth;
  const displayHeight = container.clientHeight;
  if (displayWidth <= 0 || displayHeight <= 0) return;

  const scale = Math.min(
    displayWidth / sourceWidth,
    displayHeight / sourceHeight,
  );
  const renderedWidth = sourceWidth * scale;
  const renderedHeight = sourceHeight * scale;
  const offsetX = (displayWidth - renderedWidth) / 2;
  const offsetY = (displayHeight - renderedHeight) / 2;
  const frameTimestamp = Number(data.captured_at || data.ts);
  const sourceAgeSeconds = Number.isFinite(frameTimestamp)
    ? Math.min(
        TRACKING_MAX_SOURCE_AGE_SECONDS,
        Math.max(0, Date.now() / 1000 - frameTimestamp),
      )
    : 0;
  const videoLeadSeconds = Math.min(
    1,
    Math.max(0, Number(data.video_lead_seconds) || 0),
  );
  if (connection) {
    connection.packetReceivedAt = performance.now();
    connection.sourceAgeSeconds = sourceAgeSeconds;
    connection.videoLeadSeconds = videoLeadSeconds;
  }
  const existing = new Map(
    Array.from(container.querySelectorAll(".tracking-box")).map((element) => [
      element.dataset.trackId,
      element,
    ]),
  );
  const visibleTrackIds = new Set();

  objects.forEach((object) => {
    if (!Array.isArray(object.box) || object.box.length !== 4) return;
    const [x1, y1, x2, y2] = object.box.map(Number);
    if (![x1, y1, x2, y2].every(Number.isFinite)) return;
    const trackId = String(object.track_id || "");
    if (!trackId) return;
    visibleTrackIds.add(trackId);

    let boxElement = existing.get(trackId);
    const centerX = (x1 + x2) / 2;
    const centerY = (y1 + y2) / 2;
    const previous = connection?.motion.get(trackId);
    let velocityX = previous?.velocityX || 0;
    let velocityY = previous?.velocityY || 0;
    if (
      previous
      && Number.isFinite(frameTimestamp)
      && frameTimestamp > previous.timestamp
      && frameTimestamp - previous.timestamp < 2
    ) {
      const elapsed = frameTimestamp - previous.timestamp;
      const measuredX = (centerX - previous.centerX) / elapsed;
      const measuredY = (centerY - previous.centerY) / elapsed;
      velocityX = velocityX * 0.2 + measuredX * 0.8;
      velocityY = velocityY * 0.2 + measuredY * 0.8;
    }
    connection?.motion.set(trackId, {
      centerX,
      centerY,
      timestamp: frameTimestamp,
      velocityX,
      velocityY,
    });

    if (!boxElement) {
      boxElement = document.createElement("div");
      boxElement.className = "tracking-box";
      boxElement.dataset.trackId = trackId;
      const label = document.createElement("span");
      label.className = "tracking-label";
      boxElement.appendChild(label);
      container.appendChild(boxElement);
    }

    boxElement.style.left = `${offsetX + x1 * scale}px`;
    boxElement.style.top = `${offsetY + y1 * scale}px`;
    boxElement.style.width = `${Math.max(2, (x2 - x1) * scale)}px`;
    boxElement.style.height = `${Math.max(2, (y2 - y1) * scale)}px`;
    boxElement.dataset.velocityX = String(velocityX);
    boxElement.dataset.velocityY = String(velocityY);
    boxElement.dataset.scale = String(scale);
    boxElement.classList.toggle(
      "is-predicted",
      Boolean(object.predicted),
    );
    boxElement.classList.toggle(
      "is-label-below",
      offsetY + y1 * scale < 24,
    );
    const compactLabel = (
      (x2 - x1) * scale < 42
      || (y2 - y1) * scale < 28
      || Boolean(object.predicted)
    );
    boxElement.classList.toggle("is-compact", compactLabel);
    const score = Number(object.score);
    const scoreText = Number.isFinite(score)
      ? ` • ${Math.round(score * 100)}%`
      : "";
    boxElement.querySelector(".tracking-label").textContent =
      `${object.label || `Xe ${trackId}`}${scoreText}`;
    if (compactLabel) {
      boxElement.querySelector(".tracking-label").textContent = trackId;
    }
  });

  existing.forEach((element, trackId) => {
    if (!visibleTrackIds.has(trackId)) {
      element.remove();
      connection?.motion.delete(trackId);
    }
  });

  const summary = container.querySelector(".tracking-summary");
  if (summary) {
    summary.textContent = `Đang theo dõi: ${objects.length} xe`;
    summary.classList.toggle("is-idle", objects.length === 0);
  }

  const metrics = document.getElementById(`tracking-fps-${cameraId}`);
  if (metrics) {
    const aiFps = Number(data.fps?.ai || 0);
    const cameraFps = Number(data.fps?.cam || 0);
    metrics.innerHTML = "";
    const fpsLabel = document.createElement("span");
    fpsLabel.textContent = `AI ${aiFps.toFixed(1)} FPS`;
    fpsLabel.classList.toggle("fps-warning", aiFps > 0 && aiFps < 1);
    const cameraLabel = document.createElement("span");
    cameraLabel.textContent = `CAM ${cameraFps.toFixed(1)} FPS`;
    const syncLabel = document.createElement("span");
    syncLabel.textContent = `LEAD ${Math.round(videoLeadSeconds * 1000)}ms`;
    metrics.append(fpsLabel, cameraLabel, syncLabel);
  }

  if (connection) {
    window.clearTimeout(connection.staleTimer);
    connection.staleTimer = window.setTimeout(
      () => clearTrackingOverlay(cameraId, "Mất dữ liệu tracking"),
      3500,
    );
    scheduleTrackingAnimation(cameraId);
  }
}

function closeTrackingSockets() {
  state.trackingSockets.forEach((connection) => {
    connection.closed = true;
    window.clearTimeout(connection.retryTimer);
    window.clearTimeout(connection.staleTimer);
    if (connection.animationFrame !== null) {
      window.cancelAnimationFrame(connection.animationFrame);
    }
    connection.socket?.close();
  });
  state.trackingSockets.clear();
}

function connectCameraTracking(cameraId) {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const connection = {
    closed: false,
    animationFrame: null,
    motion: new Map(),
    packetReceivedAt: performance.now(),
    videoLeadSeconds: 0,
    sourceAgeSeconds: 0,
    retryTimer: null,
    staleTimer: null,
    socket: null,
  };
  state.trackingSockets.set(cameraId, connection);
  const socket = new WebSocket(
    `${protocol}//${window.location.host}/api/cameras/${encodeURIComponent(cameraId)}/tracking`,
  );
  connection.socket = socket;

  socket.onmessage = (event) => {
    try {
      renderVehicleTracking(cameraId, JSON.parse(event.data));
    } catch (_) {
      clearTrackingOverlay(cameraId, "Dữ liệu tracking không hợp lệ");
    }
  };
  socket.onerror = () => socket.close();
  socket.onclose = () => {
    if (connection.closed) return;
    clearTrackingOverlay(cameraId, "Đang kết nối lại tracking");
    connection.retryTimer = window.setTimeout(() => {
      if (state.trackingSockets.get(cameraId) !== connection) return;
      state.trackingSockets.delete(cameraId);
      connectCameraTracking(cameraId);
    }, 2000);
  };
}

function startTrackingSockets() {
  state.cameras.forEach((camera) => connectCameraTracking(camera.id));
}

async function loadCameras() {
  const data = await request("/api/cameras");
  state.cameras = data.items || [];

  // Populate camera filter dropdown
  const prevVal = elements.cameraFilter.value;
  elements.cameraFilter.innerHTML = '<option value="">Tất cả camera</option>';
  closeTrackingSockets();
  state.cameras.forEach(cam => {
    const opt = document.createElement("option");
    opt.value = cam.name;
    opt.textContent = `${cam.name} (${cam.location})`;
    elements.cameraFilter.appendChild(opt);
  });
  elements.cameraFilter.value = prevVal;

  elements.camerasContainer.innerHTML = state.cameras.map(cam => {
    const isFile = cam.source_type === 'file';
    let videoStage = '';
    
    if (isFile) {
      const fileName = encodeURIComponent(cam.source_label);
      videoStage = `<video src="/videos/${fileName}" autoplay muted controls playsinline style="width: 100%; height: 100%; object-fit: cover; border-radius: 8px;"></video>
      <div class="video-overlay"><span>Upload</span><span>One-shot</span></div>`;
    } else {
      const streamUrl = `/go2rtc/stream.html?src=${cam.id}&mode=webrtc,mse`;
      videoStage = `<iframe id="frame-${cam.id}" src="${streamUrl}" title="Luồng camera WebRTC" allow="autoplay; fullscreen" loading="eager"></iframe>
          <div class="video-overlay"><span>WebRTC</span><span>Độ trễ thấp</span></div>`;
    }

    const reloadUrl = isFile ? '' : `/go2rtc/stream.html?src=${cam.id}&mode=webrtc,mse`;

    return `
      <article class="panel live-panel">
        <div class="panel-heading">
          <div>
            <span class="live-pill"><i></i> LIVE</span>
            <h2 title="${escapeHtml(cam.source_label || cam.name)}">${escapeHtml(cam.name)}</h2>
            <p>${escapeHtml(cam.location)}</p>
          </div>
          <div class="camera-actions">
            <button class="secondary-button reload-stream-btn" data-url="${reloadUrl}" data-id="${cam.id}" type="button" title="Tải lại" ${isFile ? 'style="display:none;"' : ''}>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M19.1 7A8 8 0 1 0 20 14h-2.1a6 6 0 1 1-.35-4H14v2h7V5h-2v2Z" /></svg>
            </button>
            <button class="secondary-button delete-camera-btn" data-id="${cam.id}" type="button" title="Xóa">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 19c0 1.1.9 2 2 2h8c1.1 0 2-.9 2-2V7H6v12zM19 4h-3.5l-1-1h-5l-1 1H5v2h14V4z"/></svg>
            </button>
          </div>
        </div>
        <div class="video-stage">
          ${videoStage}
          <div class="tracking-container" id="tracking-${escapeHtml(cam.id)}" aria-hidden="true">
            <div class="tracking-summary is-idle">Đang chờ dữ liệu AI</div>
          </div>
          <div class="fps-metrics" id="tracking-fps-${escapeHtml(cam.id)}"></div>
        </div>
      </article>`;
  }).join("");
  startTrackingSockets();
}

async function refreshAll(showMessage = false) {
  try {
    await Promise.all([loadEvents(), loadStats()]);
    if (showMessage) showToast("Đã cập nhật dữ liệu mới nhất.");
  } catch (error) {
    showToast(error.message, true);
  }
}

async function toggleRecognition() {
  const desired = elements.aiToggle.checked;
  elements.aiToggle.disabled = true;
  try {
    const status = await request(`/api/recognition/${desired ? "start" : "stop"}`, { method: "POST" });
    renderRecognition(status, true);
    showToast(desired ? "Đã bật nhận diện tự động." : "Đã tạm dừng nhận diện.");
  } catch (error) {
    elements.aiToggle.checked = !desired;
    showToast(error.message, true);
  } finally {
    elements.aiToggle.disabled = false;
  }
}

async function uploadImage(file) {
  const form = new FormData();
  form.append("file", file);
  elements.uploadButton.disabled = true;
  elements.uploadButton.textContent = "Đang nhận diện…";
  try {
    const result = await request("/api/recognize", { method: "POST", body: form });
    const message = result.count
      ? `Đã nhận diện và lưu ${result.count} biển số.`
      : "Không tìm thấy biển số đạt ngưỡng tin cậy trong ảnh.";
    showToast(message, result.count === 0);
    state.offset = 0;
    await refreshAll();
  } catch (error) {
    showToast(error.message, true);
  } finally {
    elements.uploadButton.disabled = false;
    elements.uploadButton.innerHTML = `${icons.upload} Thử nhận diện từ ảnh`;
    elements.uploadInput.value = "";
  }
}

let searchTimer;
elements.searchInput.addEventListener("input", () => {
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(() => { state.offset = 0; loadEvents().catch((error) => showToast(error.message, true)); }, 350);
});
[elements.dateFrom, elements.dateTo, elements.cameraFilter, elements.vehicleTypeFilter].forEach((input) => input.addEventListener("change", () => {
  state.offset = 0;
  loadEvents().catch((error) => showToast(error.message, true));
}));
elements.clearFilter.addEventListener("click", () => {
  elements.searchInput.value = "";
  elements.dateFrom.value = "";
  elements.dateTo.value = "";
  elements.cameraFilter.value = "";
  elements.vehicleTypeFilter.value = "";
  state.offset = 0;
  loadEvents().catch((error) => showToast(error.message, true));
});
elements.previousPage.addEventListener("click", () => {
  state.offset = Math.max(0, state.offset - state.limit);
  loadEvents().then(() => document.querySelector("#events").scrollIntoView()).catch((error) => showToast(error.message, true));
});
elements.nextPage.addEventListener("click", () => {
  state.offset += state.limit;
  loadEvents().then(() => document.querySelector("#events").scrollIntoView()).catch((error) => showToast(error.message, true));
});
elements.aiToggle.addEventListener("change", toggleRecognition);
elements.refreshButton.addEventListener("click", () => refreshAll(true));
elements.addCameraBtn.addEventListener("click", () => elements.cameraModal.showModal());

let activeTab = "rtsp";
const tabs = document.querySelectorAll(".tab-btn");
tabs.forEach(tab => {
  tab.addEventListener("click", () => {
    tabs.forEach(t => t.classList.remove("active"));
    tab.classList.add("active");
    activeTab = tab.dataset.tab;
    if (activeTab === "rtsp") {
      elements.rtspInputGroup.style.display = "block";
      elements.uploadInputGroup.style.display = "none";
      if (elements.nvrInputGroup) elements.nvrInputGroup.style.display = "none";
      elements.rtspUrlInput.required = true;
      elements.videoFileInput.required = false;
    } else if (activeTab === "nvr") {
      elements.rtspInputGroup.style.display = "none";
      elements.uploadInputGroup.style.display = "none";
      if (elements.nvrInputGroup) elements.nvrInputGroup.style.display = "flex";
      elements.rtspUrlInput.required = false;
      elements.videoFileInput.required = false;
    } else {
      elements.rtspInputGroup.style.display = "none";
      if (elements.nvrInputGroup) elements.nvrInputGroup.style.display = "none";
      elements.uploadInputGroup.style.display = "block";
      elements.rtspUrlInput.required = false;
      elements.videoFileInput.required = true;
    }
  });
});

// NVR Logic
// ============ Quản lý NVR & Camera ============
const nvrState = {
  nvrs: [],
  cameras: [],
  expanded: new Set(),
  busy: new Set(),
  discovery: { nvrId: null, channels: [], selected: new Set() },
};

const STATUS_LABEL = { online: "Trực tuyến", offline: "Mất kết nối", unknown: "Chưa rõ" };

function statusTag(status) {
  const key = STATUS_LABEL[status] ? status : "unknown";
  return `<span class="status-tag ${key}"><i></i>${STATUS_LABEL[key]}</span>`;
}

function renderNvrStats() {
  const el = document.querySelector("#nvr-stats");
  if (!el) return;
  const online = nvrState.nvrs.filter((n) => n.status === "online").length;
  const fromNvr = nvrState.cameras.filter((c) => c.nvr_id).length;
  el.innerHTML = `
    <div class="nvr-stat"><b>${nvrState.nvrs.length}</b><span>Đầu ghi NVR</span></div>
    <div class="nvr-stat"><b>${online}</b><span>NVR trực tuyến</span></div>
    <div class="nvr-stat"><b>${nvrState.cameras.length}</b><span>Tổng camera</span></div>
    <div class="nvr-stat"><b>${fromNvr}</b><span>Camera từ NVR</span></div>`;
}

function cameraRow(c) {
  const on = c.enabled !== false;
  return `<tr>
    <td><div>${escapeHtml(c.name)}</div><div class="sub">${escapeHtml(c.stream_key || c.source_label || "")}</div></td>
    <td>${c.channel ?? "-"}</td>
    <td>${escapeHtml(c.location)}</td>
    <td><span class="ai-tag ${on ? "on" : "off"}">${on ? "Bật" : "Tắt"}</span></td>
    <td style="white-space: nowrap;">
      <button type="button" data-act="edit-cam" data-id="${c.id}">Sửa</button>
      <button type="button" data-act="toggle-cam" data-id="${c.id}" data-on="${on ? 1 : 0}">${on ? "Tắt AI" : "Bật AI"}</button>
      <button type="button" data-act="del-cam" data-id="${c.id}" data-name="${escapeHtml(c.name)}">Xóa</button>
    </td>
  </tr>`;
}

function renderNvrList() {
  const list = document.querySelector("#nvr-list");
  if (!list) return;

  const standalone = nvrState.cameras.filter((c) => !c.nvr_id);
  if (nvrState.nvrs.length === 0 && standalone.length === 0) {
    list.innerHTML = `<div class="nvr-empty">Chưa có đầu ghi nào. Bấm <strong>Thêm NVR</strong> để bắt đầu.</div>`;
    return;
  }

  const cards = nvrState.nvrs.map((nvr) => {
    const open = nvrState.expanded.has(nvr.id);
    const busy = nvrState.busy.has(nvr.id);
    const cams = nvrState.cameras.filter((c) => c.nvr_id === nvr.id);
    const body = !open
      ? ""
      : `<div class="nvr-card-body">${
          cams.length === 0
            ? `<div class="nvr-empty">Chưa có camera nào. Bấm <strong>Dò kênh</strong> để thêm.</div>`
            : `<table class="cam-table">
                 <thead><tr><th>CAMERA</th><th>KÊNH</th><th>VỊ TRÍ</th><th>AI</th><th style="width:118px"></th></tr></thead>
                 <tbody>${cams.map(cameraRow).join("")}</tbody>
               </table>`
        }</div>`;

    return `<div class="nvr-card ${open ? "open" : ""}" data-id="${nvr.id}">
      <div class="nvr-card-head" data-act="toggle" data-id="${nvr.id}">
        <span class="nvr-caret">▶</span>
        <div>
          <div class="nvr-card-title">${escapeHtml(nvr.name)}</div>
          <div class="nvr-card-meta">${escapeHtml(nvr.vendor)} • ${escapeHtml(nvr.host)} • HTTP ${nvr.http_port} • RTSP ${nvr.rtsp_port} • ${nvr.camera_count} camera</div>
        </div>
        ${statusTag(nvr.status)}
        <div class="nvr-card-actions">
          <button type="button" data-act="probe" data-id="${nvr.id}" ${busy ? "disabled" : ""}>${busy ? "Đang kiểm tra…" : "Kiểm tra"}</button>
          <button type="button" data-act="discover" data-id="${nvr.id}" ${busy ? "disabled" : ""}>Dò kênh</button>
          <button type="button" data-act="edit" data-id="${nvr.id}">Sửa</button>
          <button type="button" class="danger" data-act="del-nvr" data-id="${nvr.id}">Xóa</button>
        </div>
      </div>
      ${body}
    </div>`;
  });

  if (standalone.length > 0) {
    cards.push(`<div class="nvr-card open">
      <div class="nvr-card-head" style="cursor:default">
        <div><div class="nvr-card-title">Camera độc lập</div>
        <div class="nvr-card-meta">Thêm trực tiếp bằng link RTSP hoặc video tải lên</div></div>
      </div>
      <div class="nvr-card-body">
        <table class="cam-table">
          <thead><tr><th>CAMERA</th><th>KÊNH</th><th>VỊ TRÍ</th><th>AI</th><th style="width:118px"></th></tr></thead>
          <tbody>${standalone.map(cameraRow).join("")}</tbody>
        </table>
      </div>
    </div>`);
  }

  list.innerHTML = cards.join("");
}

async function loadNvrs() {
  try {
    const [nvrs, cams] = await Promise.all([
      request("/api/nvrs"),
      request("/api/cameras").then((r) => r.items || []),
    ]);
    nvrState.nvrs = nvrs;
    nvrState.cameras = cams;
    renderNvrStats();
    renderNvrList();

    // Dropdown NVR trong form thêm camera lẻ
    if (elements.cameraNvrSelect) {
      const prev = elements.cameraNvrSelect.value;
      elements.cameraNvrSelect.innerHTML =
        '<option value="">Chọn NVR...</option>' +
        nvrs.map((n) => `<option value="${n.id}">${escapeHtml(n.name)}</option>`).join("");
      elements.cameraNvrSelect.value = prev;
    }
  } catch (err) {
    console.error("Failed to load NVRs", err);
  }
}

function openNvrForm(nvr) {
  const form = elements.nvrForm;
  form.reset();
  const isEdit = Boolean(nvr);
  document.querySelector("#nvr-form-title").textContent = isEdit ? "Sửa NVR" : "Thêm NVR Mới";
  document.querySelector("#nvr-form-id").value = isEdit ? nvr.id : "";
  document.querySelector("#nvr-password-label").textContent = isEdit
    ? "Mật khẩu mới (bỏ trống = giữ nguyên):"
    : "Mật khẩu:";
  const pwd = document.querySelector("#nvr-form-password");
  pwd.required = !isEdit;
  pwd.value = "";
  if (isEdit) {
    form.name.value = nvr.name;
    form.vendor.value = nvr.vendor;
    form.host.value = nvr.host;
    form.http_port.value = nvr.http_port;
    form.tcp_port.value = nvr.tcp_port;
    form.rtsp_port.value = nvr.rtsp_port;
    form.username.value = nvr.username || "";
  }
  elements.nvrFormModal.showModal();
}

function renderDiscovery() {
  const list = document.querySelector("#discovery-list");
  const onlyOnline = document.querySelector("#discovery-only-online").checked;
  // Dùng CHUNG một bộ lọc với phần chọn/nhập, tránh cảnh "thấy 45 dòng
  // nhưng Chọn tất cả chỉ lấy 19".
  const rows = visibleDiscoveryRows();
  const nvr = nvrState.nvrs.find((n) => n.id === nvrState.discovery.nvrId);

  if (rows.length === 0) {
    list.innerHTML = `<div class="nvr-empty">Không còn kênh nào để thêm${
      onlyOnline ? '. Thử bỏ chọn "Chỉ kênh có tín hiệu".' : "."
    }</div>`;
  } else {
    list.innerHTML = rows
      .map((ch) => {
        const checked = nvrState.discovery.selected.has(ch.channel) ? "checked" : "";
        return `<label class="chan-row">
          <input type="checkbox" data-ch="${ch.channel}" ${checked}>
          <span>
            <div class="chan-name">Kênh ${ch.channel} — ${escapeHtml(ch.name || "")}</div>
            <div class="chan-url">rtsp://${escapeHtml(nvr ? nvr.host : "")}:${nvr ? nvr.rtsp_port : ""}/…channel=${ch.channel}</div>
          </span>
          <span class="chan-status ${ch.status}">${
            ch.status === "online" ? "Có tín hiệu" : ch.status === "offline" ? "Mất tín hiệu" : "Chưa rõ"
          }</span>
        </label>`;
      })
      .join("");
  }

  updateDiscoveryFooter();
}

function visibleDiscoveryRows() {
  const onlyOnline = document.querySelector("#discovery-only-online").checked;
  const notImported = nvrState.discovery.channels.filter((ch) => !ch.imported);
  // Lúc đang dò: hiện hết để người dùng thấy danh sách (thao tác đã bị khoá).
  if (nvrState.discovery.probing) return notImported;
  // Dò xong: "Chỉ kênh có tín hiệu" phải nghĩa là ĐÚNG kênh online. Nhận cả
  // "chưa rõ" chính là lý do trước đây nhập nhầm 45 kênh chết.
  return onlyOnline
    ? notImported.filter((ch) => ch.status === "online")
    : notImported;
}

/** Cập nhật số đếm mà KHÔNG vẽ lại danh sách.
 *  Vẽ lại sẽ thay mới các ô tích -> mất lựa chọn và nhảy về đầu danh sách. */
function updateDiscoveryFooter() {
  const rows = visibleDiscoveryRows();
  const count = nvrState.discovery.selected.size;
  const probing = nvrState.discovery.probing === true;

  const label = document.querySelector("#discovery-count");
  label.textContent = probing
    ? "Đang dò tín hiệu, vui lòng đợi…"
    : `${count} đang chọn`;

  // Khoá trong lúc dò: chưa biết kênh nào sống thì chọn/nhập dễ vơ cả kênh chết.
  const importBtn = document.querySelector("#discovery-import-btn");
  importBtn.disabled = probing || count === 0;
  importBtn.textContent = count > 0 ? `Thêm ${count} camera` : "Thêm camera";

  const all = document.querySelector("#discovery-select-all");
  all.disabled = probing;
  all.checked =
    !probing && rows.length > 0 && rows.every((ch) => nvrState.discovery.selected.has(ch.channel));
  document
    .querySelectorAll("#discovery-list input[type=checkbox]")
    .forEach((box) => {
      box.disabled = probing;
    });
}

async function runDiscovery(nvrId) {
  nvrState.busy.add(nvrId);
  renderNvrList();
  try {
    const res = await request(`/api/nvrs/${nvrId}/discover`, { method: "POST" });
    nvrState.discovery = { nvrId, channels: res.channels || [], selected: new Set() };
    const nvr = nvrState.nvrs.find((n) => n.id === nvrId);
    document.querySelector("#discovery-title").textContent = `Chọn kênh để thêm — ${nvr ? nvr.name : ""}`;
    renderDiscovery();
    document.querySelector("#discovery-modal").showModal();
    // Trạng thái từ CGI thường không có; dò tín hiệu thật qua RTSP ở nền.
    probeChannelSignals(nvrId);
  } catch (err) {
    showToast("Lỗi dò kênh: " + err.message, true);
  } finally {
    nvrState.busy.delete(nvrId);
    renderNvrList();
  }
}

async function probeChannelSignals(nvrId) {
  const pending = nvrState.discovery.channels.filter(
    (ch) => !ch.imported && ch.status === "unknown"
  );
  if (pending.length === 0) return;

  const banner = document.querySelector("#discovery-probing");
  if (banner) banner.style.display = "block";
  nvrState.discovery.probing = true;
  updateDiscoveryFooter();
  try {
    const res = await request(`/api/nvrs/${nvrId}/probe-channels`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channels: pending.map((c) => c.channel) }),
    });
    // Người dùng có thể đã đóng modal hoặc dò NVR khác trong lúc chờ.
    if (nvrState.discovery.nvrId !== nvrId) return;
    const map = res.channels || {};
    nvrState.discovery.channels.forEach((ch) => {
      const status = map[ch.channel] ?? map[String(ch.channel)];
      if (status) ch.status = status;
    });
    renderDiscovery();
  } catch (err) {
    console.warn("Channel probe failed", err);
  } finally {
    if (banner) banner.style.display = "none";
    if (nvrState.discovery.nvrId === nvrId) {
      nvrState.discovery.probing = false;
      updateDiscoveryFooter();
    }
  }
}

if (elements.manageNvrBtn)
  elements.manageNvrBtn.addEventListener("click", () => {
    loadNvrs();
    elements.nvrModal.showModal();
  });

const refreshNvrBtn = document.querySelector("#refresh-nvr-btn");
if (refreshNvrBtn) refreshNvrBtn.addEventListener("click", () => loadNvrs());

if (elements.addNvrBtn) elements.addNvrBtn.addEventListener("click", () => openNvrForm(null));

// Uỷ quyền sự kiện cho toàn bộ danh sách NVR
const nvrListEl = document.querySelector("#nvr-list");
if (nvrListEl)
  nvrListEl.addEventListener("click", async (e) => {
    const target = e.target.closest("[data-act]");
    if (!target) return;
    const { act, id } = target.dataset;

    if (act === "toggle") {
      nvrState.expanded.has(id) ? nvrState.expanded.delete(id) : nvrState.expanded.add(id);
      renderNvrList();
      return;
    }
    e.stopPropagation();

    if (act === "probe") {
      nvrState.busy.add(id);
      renderNvrList();
      try {
        const res = await request(`/api/nvrs/${id}/probe`, { method: "POST" });
        showToast(res.status === "online" ? "NVR trực tuyến" : "Không kết nối được NVR", res.status !== "online");
      } catch (err) {
        showToast("Lỗi kiểm tra: " + err.message, true);
      } finally {
        nvrState.busy.delete(id);
        await loadNvrs();
      }
    } else if (act === "discover") {
      await runDiscovery(id);
    } else if (act === "edit") {
      openNvrForm(nvrState.nvrs.find((n) => n.id === id));
    } else if (act === "del-nvr") {
      const nvr = nvrState.nvrs.find((n) => n.id === id);
      const n = nvr ? nvr.camera_count : 0;
      if (!confirm(`Xóa NVR "${nvr ? nvr.name : ""}"${n ? ` và ${n} camera của nó` : ""}?`)) return;
      try {
        await request(`/api/nvrs/${id}`, { method: "DELETE" });
        showToast("Đã xóa NVR");
        await Promise.all([loadNvrs(), loadCameras()]);
      } catch (err) {
        showToast("Lỗi: " + err.message, true);
      }
    } else if (act === "del-cam") {
      if (!confirm(`Xóa camera "${target.dataset.name}"?`)) return;
      try {
        await request(`/api/cameras/${id}`, { method: "DELETE" });
        showToast("Đã xóa camera");
        await Promise.all([loadNvrs(), loadCameras()]);
      } catch (err) {
        showToast("Lỗi: " + err.message, true);
      }
    } else if (act === "edit-cam") {
      const cam = nvrState.cameras.find((c) => c.id === id);
      if (!cam) return;
      const name = prompt("Tên camera:", cam.name);
      if (name === null) return;
      const location = prompt("Vị trí:", cam.location);
      if (location === null) return;
      try {
        await request(`/api/cameras/${id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: name.trim(), location: location.trim() }),
        });
        showToast("Đã cập nhật camera");
        await Promise.all([loadNvrs(), loadCameras()]);
      } catch (err) {
        showToast("Lỗi: " + err.message, true);
      }
    } else if (act === "toggle-cam") {
      const turnOn = target.dataset.on !== "1";
      try {
        await request(`/api/cameras/${id}`, {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: turnOn }),
        });
        showToast(turnOn ? "Đã bật AI cho camera" : "Đã tắt AI cho camera");
        await loadNvrs();
      } catch (err) {
        showToast("Lỗi: " + err.message, true);
      }
    }
  });

if (elements.nvrForm)
  elements.nvrForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(elements.nvrForm).entries());
    const id = data.id;
    delete data.id;
    data.http_port = Number(data.http_port);
    data.tcp_port = Number(data.tcp_port);
    data.rtsp_port = Number(data.rtsp_port);
    // Sửa mà bỏ trống mật khẩu = giữ nguyên mật khẩu cũ.
    if (id && !data.password) delete data.password;

    try {
      await request(id ? `/api/nvrs/${id}` : "/api/nvrs", {
        method: id ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(data),
      });
      showToast(id ? "Đã cập nhật NVR" : "Thêm NVR thành công!");
      elements.nvrFormModal.close();
      loadNvrs();
    } catch (err) {
      showToast("Lỗi: " + err.message, true);
    }
  });

// ---- Modal dò kênh ----
const discoveryList = document.querySelector("#discovery-list");
if (discoveryList)
  discoveryList.addEventListener("change", (e) => {
    const ch = Number(e.target.dataset.ch);
    if (!ch) return;
    e.target.checked ? nvrState.discovery.selected.add(ch) : nvrState.discovery.selected.delete(ch);
    updateDiscoveryFooter();
  });

const selectAllEl = document.querySelector("#discovery-select-all");
if (selectAllEl)
  selectAllEl.addEventListener("change", (e) => {
    const rows = visibleDiscoveryRows();
    nvrState.discovery.selected = e.target.checked ? new Set(rows.map((c) => c.channel)) : new Set();
    // Đổi trạng thái ô tích tại chỗ, không vẽ lại để giữ vị trí cuộn.
    document
      .querySelectorAll("#discovery-list input[type=checkbox]")
      .forEach((box) => {
        box.checked = nvrState.discovery.selected.has(Number(box.dataset.ch));
      });
    updateDiscoveryFooter();
  });

const onlyOnlineEl = document.querySelector("#discovery-only-online");
if (onlyOnlineEl)
  onlyOnlineEl.addEventListener("change", () => {
    nvrState.discovery.selected.clear();
    renderDiscovery();
  });

const importBtnEl = document.querySelector("#discovery-import-btn");
if (importBtnEl)
  importBtnEl.addEventListener("click", async () => {
    const { nvrId, channels, selected } = nvrState.discovery;
    if (!nvrId || selected.size === 0) return;
    const picked = channels.filter((c) => selected.has(c.channel));

    // Mỗi camera chạy một worker AI trên GPU. Thêm quá nhiều cùng lúc sẽ
    // làm nghẽn máy, nên cảnh báo trước khi nhận.
    const dead = picked.filter((c) => c.status !== "online");
    const warnings = [];
    if (dead.length)
      warnings.push(`${dead.length} kênh KHÔNG có tín hiệu (kênh ${dead.map((c) => c.channel).join(", ")})`);
    if (nvrState.cameras.length + picked.length > 16)
      warnings.push(
        `Tổng sẽ là ${nvrState.cameras.length + picked.length} camera — mỗi camera chạy một worker AI trên GPU, quá nhiều sẽ gây nghẽn`
      );
    if (warnings.length && !confirm(`Lưu ý:\n\n• ${warnings.join("\n• ")}\n\nVẫn tiếp tục thêm ${picked.length} camera?`))
      return;

    importBtnEl.disabled = true;
    importBtnEl.textContent = `Đang thêm ${picked.length} camera…`;
    try {
      const res = await request(`/api/nvrs/${nvrId}/import`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          channels: picked.map((c) => ({ channel: c.channel, name: c.name || "" })),
          quality: document.querySelector("#discovery-quality").value,
        }),
      });
      const failed = (res.skipped || []).length;
      showToast(
        `Đã thêm ${res.created_count} camera${failed ? `, bỏ qua ${failed} kênh` : ""}`,
        failed > 0
      );
      document.querySelector("#discovery-modal").close();
      nvrState.expanded.add(nvrId);
      await Promise.all([loadNvrs(), loadCameras()]);
    } catch (err) {
      showToast("Lỗi thêm camera: " + err.message, true);
    } finally {
      importBtnEl.disabled = false;
      importBtnEl.textContent = "Thêm camera";
    }
  });

if (elements.scanNvrChannelsBtn)
  elements.scanNvrChannelsBtn.addEventListener("click", async () => {
    const nvrId = elements.cameraNvrSelect.value;
    if (!nvrId) return showToast("Vui lòng chọn NVR trước", true);

    elements.scanNvrChannelsBtn.disabled = true;
    elements.scanNvrChannelsBtn.textContent = "Đang quét...";
    try {
      const res = await request(`/api/nvrs/${nvrId}/discover`, { method: "POST" });
      elements.cameraChannelSelect.innerHTML =
        '<option value="">Chọn kênh...</option>' +
        res.channels
          .map((ch) => {
            const mark = ch.imported
              ? " (đã thêm)"
              : ch.status === "online"
              ? " ✓ có tín hiệu"
              : ch.status === "offline"
              ? " ✕ mất tín hiệu"
              : "";
            return `<option value="${ch.channel}" ${ch.imported ? "disabled" : ""}>Kênh ${ch.channel} - ${escapeHtml(ch.name)}${mark}</option>`;
          })
          .join("");
    } catch (err) {
      showToast("Lỗi quét kênh: " + err.message, true);
    } finally {
      elements.scanNvrChannelsBtn.disabled = false;
      elements.scanNvrChannelsBtn.textContent = "Quét kênh";
    }
  });

// Load NVRs initially
loadNvrs();

elements.cameraForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const formData = new FormData(elements.cameraForm);
  const name = formData.get("name");
  const location = formData.get("location");
  elements.submitBtn.disabled = true;
  elements.submitBtn.textContent = "Đang xử lý...";
  try {
    let res;
    if (activeTab === "rtsp") {
      const rtspUrl = formData.get("rtsp_url");
      res = await fetch("/api/cameras", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, location, rtsp_url: rtspUrl }),
      });
    } else if (activeTab === "nvr") {
      const nvrId = formData.get("nvr_id");
      const channel = Number(formData.get("channel"));
      if (!nvrId || !channel) throw new Error("Vui lòng chọn NVR và kênh");
      res = await fetch("/api/cameras", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, location, rtsp_url: "", nvr_id: nvrId, channel }),
      });
    } else {
      const videoFile = formData.get("video_file");
      if (!videoFile || videoFile.size === 0) {
        throw new Error("Vui lòng chọn file video");
      }
      const uploadData = new FormData();
      uploadData.append("name", name);
      uploadData.append("location", location);
      uploadData.append("video", videoFile);
      res = await fetch("/api/cameras/upload", {
        method: "POST",
        body: uploadData,
      });
    }
    if (res.ok) {
      elements.cameraModal.close();
      elements.cameraForm.reset();
      showToast("Thêm camera thành công!");
      refreshAll();
    } else {
      const error = await res.json();
      alert("Lỗi: " + (error.detail || "Không thể thêm camera"));
    }
  } catch (err) {
    alert("Lỗi kết nối: " + err.message);
  } finally {
    elements.submitBtn.disabled = false;
    elements.submitBtn.textContent = "Lưu Camera";
  }
});

elements.camerasContainer.addEventListener("click", async (e) => {
  const deleteBtn = e.target.closest(".delete-camera-btn");
  if (deleteBtn) {
    if (!confirm("Bạn có chắc chắn muốn xóa camera này?")) return;
    try {
      await request(`/api/cameras/${deleteBtn.dataset.id}`, { method: "DELETE" });
      showToast("Đã xóa camera");
      await loadCameras();
    } catch (err) {
      showToast(err.message, true);
    }
  }
  const reloadBtn = e.target.closest(".reload-stream-btn");
  if (reloadBtn) {
    const frame = document.querySelector(`#frame-${reloadBtn.dataset.id}`);
    if (frame) {
      frame.src = "about:blank";
      setTimeout(() => { frame.src = `${reloadBtn.dataset.url}&reload=${Date.now()}`; }, 120);
    }
  }
});
elements.uploadButton.addEventListener("click", () => elements.uploadInput.click());
elements.uploadInput.addEventListener("change", () => {
  if (elements.uploadInput.files[0]) uploadImage(elements.uploadInput.files[0]);
});

const observer = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (entry.isIntersecting) {
      document.querySelectorAll("[data-nav]").forEach((item) => item.classList.toggle("active", item.dataset.nav === entry.target.id));
    }
  }
}, { rootMargin: "-30% 0px -60%" });
observer.observe(document.querySelector("#live"));
observer.observe(document.querySelector("#events"));

updateClock();
window.setInterval(updateClock, 1000);
Promise.all([loadCameras(), refreshAll()]).catch((error) => showToast(error.message, true));
state.pollTimer = window.setInterval(() => refreshAll(), 5000);

async function pollQueue() {
  if (!state.cameras || state.cameras.length === 0) {
    return;
  }
  try {
    const promises = state.cameras.map(cam => request(`/api/cameras/${cam.id}/queue`).catch(() => ({items: []})));
    const results = await Promise.all(promises);
    
    let allItems = [];
    results.forEach((res, index) => {
        if (res.items) {
            res.items.forEach(item => {
                item.camera_name = state.cameras[index].name;
                allItems.push(item);
            });
        }
    });
    
    allItems.sort((a, b) => new Date(b.queued_at) - new Date(a.queued_at));
    allItems = allItems.slice(0, 16); // limit to top 16 recent items across all cameras

    const container = document.querySelector("#queue-container");
    const queueCount = document.querySelector("#queue-count");
    const emptyState = document.querySelector("#queue-empty-state");
    
    if (allItems.length === 0) {
      queueCount.textContent = "0 đối tượng";
      container.innerHTML = "";
      emptyState.style.display = "flex";
    } else {
      queueCount.textContent = `${allItems.length} đối tượng đang theo dõi/đã chốt`;
      emptyState.style.display = "none";
      
      while (container.children.length > allItems.length) {
          container.removeChild(container.lastChild);
      }
      while (container.children.length < allItems.length) {
          const div = document.createElement('div');
          div.style.cssText = "flex-shrink: 0; width: 100%; border-radius: 8px; overflow: hidden; background: #000; border: 1px solid #27272a; display: flex; flex-direction: column; position: relative;";
          div.innerHTML = `
            <img style="width: 100%; height: auto; display: block; aspect-ratio: 16/9; object-fit: cover;" />
            <div class="badge-container"></div>
            <div class="info-container" style="padding: 6px; font-size: 13px; text-align: center; background: #111827; font-weight: 500;">
              <div class="cam-name" style="color: #fff; font-size: 11px; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;"></div>
              <span class="status-text"></span>
            </div>
          `;
          container.appendChild(div);
      }
      
      allItems.forEach((item, i) => {
          const div = container.children[i];
          const img = div.querySelector('img');
          const badgeContainer = div.querySelector('.badge-container');
          const camName = div.querySelector('.cam-name');
          const statusText = div.querySelector('.status-text');
          const infoContainer = div.querySelector('.info-container');
          
          const newSrc = item.image_url
            || (item.thumbnail ? `data:image/jpeg;base64,${item.thumbnail}` : "");
          if (img.getAttribute("src") !== newSrc) {
            img.setAttribute("src", newSrc);
          }
          
          let statusColor = "#a1a1aa";
          if (item.kind === "completed_track") {
            statusColor = "#4ade80";
          } else if (item.kind === "active_track") {
            statusColor = "#facc15";
          }
          
          infoContainer.style.color = statusColor;
          camName.textContent = `🎥 ${item.camera_name}`;
          statusText.textContent = `${formatDateTime(item.queued_at).split(' ')[1] || item.queued_at} - ${item.status || "Đang theo dõi"}`;
          
          const badgeParts = [];
          if (item.plate) {
            badgeParts.push(escapeHtml(item.plate));
          }
          const quality = Number(item.quality_score);
          if (Number.isFinite(quality)) {
            badgeParts.push(`${quality.toFixed(1)}%`);
          }
          const badgeHtml = badgeParts.length > 0
            ? `<div style="position:absolute;top:4px;right:4px;background:#16a34a;color:#fff;padding:2px 6px;border-radius:4px;font-size:11px;font-weight:bold;">${badgeParts.join(" • ")}</div>`
            : "";
          if (badgeContainer.innerHTML !== badgeHtml) badgeContainer.innerHTML = badgeHtml;
      });
    }
  } catch (e) {
  }
}
window.setInterval(pollQueue, 1000);

async function pollUnrecognized() {
  if (!state.cameras || state.cameras.length === 0) {
    return;
  }
  const container = document.querySelector("#unread-container");
  const countLabel = document.querySelector("#unread-count");
  const emptyState = document.querySelector("#unread-empty-state");
  if (!container || !countLabel || !emptyState) {
    return;
  }
  try {
    const results = await Promise.all(
      state.cameras.map((cam) =>
        request(`/api/cameras/${cam.id}/unrecognized`).catch(() => ({ items: [] }))
      )
    );

    let allItems = [];
    results.forEach((res, index) => {
      (res.items || []).forEach((item) => {
        item.camera_name = state.cameras[index].name;
        allItems.push(item);
      });
    });

    allItems.sort((a, b) => new Date(b.last_seen_at) - new Date(a.last_seen_at));
    allItems = allItems.slice(0, 16);

    if (allItems.length === 0) {
      countLabel.textContent = "0 xe";
      container.innerHTML = "";
      emptyState.style.display = "flex";
      return;
    }

    countLabel.textContent = `${allItems.length} xe chưa rõ biển`;
    emptyState.style.display = "none";

    while (container.children.length > allItems.length) {
      container.removeChild(container.lastChild);
    }
    while (container.children.length < allItems.length) {
      const div = document.createElement("div");
      div.style.cssText =
        "flex-shrink: 0; width: 100%; border-radius: 8px; overflow: hidden; background: #000; border: 1px solid #7f1d1d; display: flex; flex-direction: column; position: relative;";
      div.innerHTML = `
        <img style="width: 100%; height: auto; display: block; aspect-ratio: 16/9; object-fit: cover; cursor: zoom-in;" />
        <div class="badge-container"></div>
        <div class="info-container" style="padding: 6px; font-size: 13px; text-align: center; background: #111827; font-weight: 500; color: #fca5a5;">
          <div class="cam-name" style="color: #fff; font-size: 11px; margin-bottom: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;"></div>
          <span class="status-text"></span>
        </div>
      `;
      container.appendChild(div);
    }

    allItems.forEach((item, i) => {
      const div = container.children[i];
      const img = div.querySelector("img");
      const badgeContainer = div.querySelector(".badge-container");
      const camName = div.querySelector(".cam-name");
      const statusText = div.querySelector(".status-text");

      const newSrc = item.thumbnail ? `data:image/jpeg;base64,${item.thumbnail}` : "";
      if (img.getAttribute("src") !== newSrc) {
        img.setAttribute("src", newSrc);
      }

      camName.textContent = `🎥 ${item.camera_name}`;
      const seenAt = formatDateTime(item.last_seen_at).split(" ")[1] || item.last_seen_at;
      statusText.textContent = `${seenAt} • ${item.track_hits} khung`;

      const badgeHtml = `<div style="position:absolute;top:4px;right:4px;background:#b91c1c;color:#fff;padding:2px 6px;border-radius:4px;font-size:11px;font-weight:bold;">${escapeHtml(
        item.category || "Xe"
      )} ${escapeHtml(item.track_code || "")}</div>`;
      if (badgeContainer.innerHTML !== badgeHtml) badgeContainer.innerHTML = badgeHtml;
    });
  } catch (e) {
  }
}
window.setInterval(pollUnrecognized, 2000);

// --- Lightbox / Zoom Logic ---
const lightbox = document.getElementById("lightbox");
const lightboxImg = document.getElementById("lightbox-img");
let scale = 1;
let translateX = 0;
let translateY = 0;
let isDragging = false;
let startX, startY;

function updateTransform() {
  lightboxImg.style.transform = `translate(${translateX}px, ${translateY}px) scale(${scale})`;
}

function resetLightbox() {
  scale = 1;
  translateX = 0;
  translateY = 0;
  updateTransform();
}

document.addEventListener("click", (e) => {
  // Open lightbox when clicking an event image, or an unrecognized vehicle
  const eventImg =
    e.target.closest(".event-scene img") || e.target.closest("#unread-container img");
  if (eventImg && eventImg.getAttribute("src")) {
    lightboxImg.src = eventImg.src;
    resetLightbox();
    lightbox.classList.add("show");
  }
  
  // Close lightbox when clicking outside the image or on close button
  if (e.target.closest(".lightbox-close") || (e.target === lightbox)) {
    lightbox.classList.remove("show");
  }
});

lightboxImg.addEventListener("wheel", (e) => {
  e.preventDefault();
  const zoomIntensity = 0.1;
  const oldScale = scale;
  scale += e.deltaY < 0 ? zoomIntensity : -zoomIntensity;
  scale = Math.max(0.5, Math.min(scale, 10)); // limit scale
  updateTransform();
});

lightboxImg.addEventListener("mousedown", (e) => {
  isDragging = true;
  startX = e.clientX - translateX;
  startY = e.clientY - translateY;
});

document.addEventListener("mousemove", (e) => {
  if (!isDragging) return;
  translateX = e.clientX - startX;
  translateY = e.clientY - startY;
  updateTransform();
});

document.addEventListener("mouseup", () => {
  isDragging = false;
});

document.getElementById('open-timeline-btn').addEventListener('click', async () => {
  document.getElementById('timeline-modal').showModal();
  const container = document.getElementById('timeline-container');
  container.innerHTML = '<div style="text-align:center; padding: 40px; color: #9ca3af;">Đang tải dữ liệu...</div>';
  try {
    const res = await fetch('/api/cameras/timeline?hours=24');
    const data = await res.json();
    container.innerHTML = '';
    for (const [camId, logs] of Object.entries(data)) {
      const camConfig = CONFIG.cameras.find(c => c.id === camId) || { name: camId };
      const section = document.createElement('div');
      
      let html = `<div style="margin-bottom: 8px; font-weight: 500;">${camConfig.name}</div>`;
      
      // Build timeline bar (simple representation)
      html += `<div style="height: 12px; border-radius: 6px; background: #374151; display: flex; overflow: hidden; margin-bottom: 8px;">`;
      
      // If no logs, assume online (for visual)
      if (logs.length === 0) {
        html += `<div style="flex-grow: 1; background: #22c55e;"></div>`;
      } else {
        const now = new Date().getTime();
        const start = now - 24 * 3600 * 1000;
        let lastTime = start;
        let lastStatus = 'online';
        
        for (const log of logs) {
          const logTime = new Date(log.timestamp).getTime();
          if (logTime < start) continue;
          
          const widthPct = Math.max(0, (logTime - lastTime) / (24 * 3600 * 1000)) * 100;
          const color = lastStatus === 'online' ? '#22c55e' : (lastStatus === 'no_ai' ? '#eab308' : '#ef4444');
          
          html += `<div style="width: ${widthPct}%; background: ${color};"></div>`;
          
          lastTime = logTime;
          lastStatus = log.status;
        }
        
        // Fill to now
        const finalWidth = Math.max(0, (now - lastTime) / (24 * 3600 * 1000)) * 100;
        const color = lastStatus === 'online' ? '#22c55e' : (lastStatus === 'no_ai' ? '#eab308' : '#ef4444');
        html += `<div style="width: ${finalWidth}%; background: ${color};"></div>`;
      }
      html += `</div>`;
      
      // Build text logs
      html += `<div style="font-size: 12px; color: #9ca3af; display: flex; flex-direction: column; gap: 4px;">`;
      if (logs.length === 0) {
        html += `<div>Không có sự cố nào trong 24h qua.</div>`;
      } else {
        for (const log of logs.slice().reverse()) {
          const timeStr = new Date(log.timestamp).toLocaleString('vi-VN');
          const statusText = log.status === 'online' ? '<span style="color:#22c55e">Khôi phục hoạt động</span>' : (log.status === 'no_ai' ? '<span style="color:#eab308">Mất AI</span>' : '<span style="color:#ef4444">Mất tín hiệu</span>');
          html += `<div>[${timeStr}] - ${statusText}</div>`;
        }
      }
      html += `</div>`;
      
      section.innerHTML = html;
      container.appendChild(section);
    }
  } catch (err) {
    container.innerHTML = '<div style="color: #ef4444; text-align: center; padding: 20px;">Lỗi khi tải dữ liệu</div>';
  }
});

