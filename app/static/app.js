const state = {
  limit: 24,
  offset: 0,
  total: 0,
  pollTimer: null,
  trackingSockets: new Map(),
  cameras: [],
  health: {},
  onlyAi: false,
  sort: "ten",
  showRoi: false,
};
const TRACKING_MAX_SOURCE_AGE_SECONDS = 0.75;

// Vùng nhận diện mặc định khi camera chưa đặt riêng: 60% dưới khung hình.
// Phải khớp với RecognitionWorker.DEFAULT_ROI_POINTS ở app/worker.py (lý do
// chọn 0,4 ghi ở đó) — lệch nhau thì người xem thấy một vùng còn máy đọc theo
// vùng khác, tức là chỉ báo nói dối.
const DEFAULT_ROI = [[0, 0.4], [1, 0.4], [1, 1], [0, 1]];

function loadViewPrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem("camai-live-view") || "{}");
    if (typeof saved.onlyAi === "boolean") state.onlyAi = saved.onlyAi;
    if (typeof saved.showRoi === "boolean") state.showRoi = saved.showRoi;
    if (typeof saved.sort === "string") state.sort = saved.sort;
  } catch (error) { /* cấu hình hỏng thì dùng mặc định */ }
}

function saveViewPrefs() {
  try {
    localStorage.setItem("camai-live-view", JSON.stringify({
      onlyAi: state.onlyAi, showRoi: state.showRoi, sort: state.sort,
    }));
  } catch (error) { /* chế độ riêng tư chặn localStorage */ }
}

/** Thứ hạng sắp xếp theo trạng thái: nhỏ hơn = cần chú ý hơn. */
function troubleRank(camera) {
  const status = state.health[camera.id];
  if (!status) return 3;
  if (!status.enabled) return 4;
  if (!status.running || !status.stream_connected) return 0;
  if (status.last_error || Number(status.fps?.cam || 0) < 1) return 1;
  return 2;
}

function orderedCameras() {
  const list = state.onlyAi
    ? state.cameras.filter((camera) => camera.enabled !== false)
    : state.cameras.slice();
  const byName = (a, b) => a.name.localeCompare(b.name, "vi");
  if (state.sort === "vitri") {
    list.sort((a, b) => (a.location || "").localeCompare(b.location || "", "vi") || byName(a, b));
  } else if (state.sort === "loi") {
    list.sort((a, b) => troubleRank(a) - troubleRank(b) || byName(a, b));
  } else if (state.sort === "xe") {
    const tracked = (c) => Number(state.health[c.id]?.tracked_vehicles || 0);
    list.sort((a, b) => tracked(b) - tracked(a) || byName(a, b));
  } else {
    list.sort(byName);
  }
  return list;
}

function roiPolygonMarkup(camera) {
  const points =
    Array.isArray(camera.roi_polygon) && camera.roi_polygon.length >= 3
      ? camera.roi_polygon
      : DEFAULT_ROI;
  const isDefault = points === DEFAULT_ROI;
  const pairs = points.map(([x, y]) => `${x * 100},${y * 100}`).join(" ");
  return `<svg class="tile-roi ${isDefault ? "is-default" : ""}" viewBox="0 0 100 100"
    preserveAspectRatio="none" ${state.showRoi ? "" : "hidden"}><polygon points="${pairs}" /></svg>`;
}

// Vùng BỎ QUA: chỗ có chữ in chìm (tên camera, đồng hồ) mà bộ dò biển hay bắt
// nhầm thành biển số. Chỉ vẽ ở trang TRỰC TIẾP — tường video cố ý không có,
// vì tường là để nhìn hình trên màn lớn, không phải để chỉnh cấu hình.
function ignorePolygonMarkup(camera) {
  const groups = Array.isArray(camera.ignore_polygons)
    ? camera.ignore_polygons.filter((p) => Array.isArray(p) && p.length >= 3)
    : [];
  if (!groups.length) return "";
  const shapes = groups
    .map(
      (points) =>
        `<polygon points="${points.map(([x, y]) => `${x * 100},${y * 100}`).join(" ")}" />`,
    )
    .join("");
  return `<svg class="tile-ignore" viewBox="0 0 100 100" preserveAspectRatio="none"
    ${state.showRoi ? "" : "hidden"}>${shapes}</svg>`;
}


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

  // Mô hình AI hỏng thì KHÔNG được báo "Hệ thống trực tuyến". Đã xảy ra thật:
  // tệp mô hình trong nhớ đệm hỏng (INVALID_PROTOBUF) nên OCR chết hoàn toàn,
  // nhưng lỗi chỉ được ghi vào #ai-state-title vốn nằm trong một khối
  // display:none — camera vẫn chạy, đèn vẫn xanh, không ai biết gì suốt hàng
  // giờ. Ô trạng thái ở thanh bên là chỗ NHÌN THẤY được, nên báo ở đây.
  if (modelError) {
    elements.sideStatusDot.classList.add("error");
    elements.sideStatusTitle.textContent = "AI không đọc được biển";
    elements.sideStatusCopy.textContent = modelError;
    elements.cameraDetail.textContent = "Mô hình nhận diện lỗi";
    elements.aiStateTitle.textContent = "Mô hình nhận diện lỗi";
    elements.aiStateCopy.textContent = modelError;
    return;
  }
  if (!allReady && enabled) {
    elements.sideStatusDot.classList.add("error");
    elements.sideStatusTitle.textContent = "Đang tải mô hình AI";
    elements.sideStatusCopy.textContent = "Chưa đọc được biển cho tới khi xong";
  } else {
    elements.sideStatusDot.classList.add("online");
    elements.sideStatusTitle.textContent = "Hệ thống trực tuyến";
    elements.sideStatusCopy.textContent = connected ? "AI đang phân tích" : "WebRTC đã sẵn sàng";
  }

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
  // Giữ lại để sắp xếp theo trạng thái/số xe mà không phải gọi thêm API.
  state.health = stats.recognition || {};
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
  // Hộp phải được đẩy tới trước đúng bằng KHOẢNG THỜI GIAN nó bị chậm so với
  // khung hình đang hiển thị, không hơn:
  //     độ trễ đường AI (chụp -> xử lý xong)  +  thời gian gói đã nằm ở đây
  //   - độ trễ của chính luồng video (WebRTC)
  //
  // Bản cũ cộng videoLeadSeconds LÊN TRÊN sourceAgeSeconds, trong khi cả hai
  // cùng bù cho một độ trễ -> ngoại suy thừa. Đo 1.100 mẫu xe đang chạy:
  // hộp vượt lên trước xe +88,6px (trung vị), tức thừa ~0,8 giây. Xe đứng im
  // không lộ ra vì vận tốc bằng 0 — đúng triệu chứng người dùng báo.
  // Bỏ phần cộng chồng: sai số trung vị còn +13,8px.
  const predictionSeconds = Math.min(
    TRACKING_MAX_SOURCE_AGE_SECONDS,
    Math.max(
      0,
      connection.pipelineSeconds
        + elapsedSeconds
        - connection.videoLeadSeconds,
    ),
  );
  container.querySelectorAll(".tracking-box").forEach((box) => {
    const velocityX = Number(box.dataset.velocityX || 0);
    const velocityY = Number(box.dataset.velocityY || 0);
    const scale = Number(box.dataset.scale || 1);
    box.style.transform = `translate(${velocityX * scale * predictionSeconds}px, ${velocityY * scale * predictionSeconds}px)`;
  });

  connection.animationFrame = null;
  if (predictionSeconds < TRACKING_MAX_SOURCE_AGE_SECONDS) {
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
  // Độ trễ của đường AI, tính bằng HIỆU HAI MỐC CÙNG PHÍA MÁY CHỦ.
  // KHÔNG lấy Date.now() của trình duyệt trừ mốc của máy chủ: hai đồng hồ đó
  // độc lập (máy chủ chạy trong container), lệch bao nhiêu thì hộp bị ném đi
  // bấy nhiêu, và chỉ xe đang chuyển động mới lộ ra.
  const processedTimestamp = Number(data.processed_at);
  const pipelineSeconds = (
    Number.isFinite(frameTimestamp) && Number.isFinite(processedTimestamp)
      ? Math.min(
          TRACKING_MAX_SOURCE_AGE_SECONDS,
          Math.max(0, processedTimestamp - frameTimestamp),
        )
      : 0
  );
  const videoLeadSeconds = Math.min(
    1,
    Math.max(0, Number(data.video_lead_seconds) || 0),
  );
  if (connection) {
    connection.packetReceivedAt = performance.now();
    connection.pipelineSeconds = pipelineSeconds;
    connection.videoLeadSeconds = videoLeadSeconds;
    connection.cameraFps = Number(data.fps?.cam || 0);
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
    const category = String(object.category || "Phương tiện");
    boxElement.querySelector(".tracking-label").textContent = compactLabel
      ? `${category} · ${trackId}`
      : `${object.label || `${category} ${trackId}`}${scoreText}`;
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
    // Đơn vị là LƯỢT ĐỌC, không phải xe: bộ đếm tăng mỗi khi một ảnh cắt xe
    // được đọc biển xong, mà một xe bị đọc lại tới 20 lần khi nó tiến lại gần
    // (xem OCR_MAX_ATTEMPTS_PER_TRACK). 60 lượt/phút có thể chỉ là 3-4 xe.
    // Bỏ "FPS" vì khâu này chạy rất thưa: giá trị điển hình dưới 1 trông như
    // hệ thống sắp chết, trong khi đó là trạng thái bình thường.
    fpsLabel.textContent = `AI ${Math.round(aiFps * 60)} lượt/phút`;
    // Chỉ cảnh báo khi CÓ xe trên màn hình mà vẫn không đọc được xe nào —
    // đó mới là bất thường. Ngưỡng cũ (aiFps < 1) luôn bật với mọi camera
    // vắng xe, vì dưới 1 xe/giây là trạng thái BÌNH THƯỜNG chứ không phải lỗi.
    fpsLabel.classList.toggle(
      "fps-warning",
      objects.length > 0 && aiFps === 0,
    );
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
    pipelineSeconds: 0,
    cameraFps: 0,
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

// Trình phát nối THẲNG go2rtc thay vì qua proxy /go2rtc/ của backend: tiến
// trình Python đọc khung cho hàng chục camera nên nghẽn GIL, mọi yêu cầu qua nó
// mất 15-60s và trình duyệt bỏ cuộc trước khi luồng kịp mở. Cổng 1984 do
// docker-compose.yml mở, chỉ bind 127.0.0.1.
const GO2RTC_ORIGIN = `${location.protocol}//${location.hostname}:1984`;
const STREAM_WATCHDOG_INTERVAL_MS = 5000;
const STREAM_STALL_GRACE_MS = 12000;
const STREAM_FRAME_STALL_MS = 10000;
const STREAM_AUTO_REFRESH_MS = 120000;
const STREAM_AUTO_REFRESH_JITTER_MS = 60000;
const STREAM_RELOAD_COOLDOWN_MS = 45000;
const STREAM_AI_ALIVE_MS = 6000;
let streamWatchdogTimer = null;

function streamPlayerUrl(cameraId) {
  return `${GO2RTC_ORIGIN}/stream.html?src=${encodeURIComponent(cameraId)}&mode=webrtc,mse`;
}

function withReloadToken(url) {
  const separator = url.includes("?") ? "&" : "?";
  return `${url}${separator}reload=${Date.now()}`;
}

function nextAutoRefreshAt(now) {
  return now + STREAM_AUTO_REFRESH_MS + Math.random() * STREAM_AUTO_REFRESH_JITTER_MS;
}

function setStreamRefreshing(frame, refreshing) {
  const stage = frame.closest(".video-stage");
  if (!stage) return;

  const previousTimer = Number(frame.dataset.refreshTimer || 0);
  if (previousTimer) window.clearTimeout(previousTimer);

  stage.classList.toggle("is-refreshing-stream", refreshing);
  if (!refreshing) {
    delete frame.dataset.refreshTimer;
    return;
  }

  frame.dataset.refreshTimer = String(window.setTimeout(() => {
    stage.classList.remove("is-refreshing-stream");
    delete frame.dataset.refreshTimer;
  }, 1800));
}

function mountLiveFrame(frame) {
  const now = performance.now();
  frame.dataset.mounted = "1";
  frame.dataset.mountedAt = String(now);
  frame.dataset.lastReloadAt = String(now);
  frame.dataset.lastVideoProgressAt = String(now);
  frame.dataset.nextGuardAt = String(nextAutoRefreshAt(now));
  delete frame.dataset.lastVideoTime;
  frame.src = withReloadToken(frame.dataset.src);
}

function unmountLiveFrame(frame) {
  delete frame.dataset.mounted;
  delete frame.dataset.mountedAt;
  delete frame.dataset.lastReloadAt;
  delete frame.dataset.lastVideoProgressAt;
  delete frame.dataset.nextGuardAt;
  delete frame.dataset.lastVideoTime;
  delete frame.dataset.reloadReason;
  frame.src = "about:blank";
  setStreamRefreshing(frame, false);
}

function reloadLiveFrame(frame, reason = "watchdog") {
  if (frame.dataset.mounted !== "1") return false;

  const now = performance.now();
  const lastReloadAt = Number(frame.dataset.lastReloadAt || 0);
  if (reason !== "manual" && now - lastReloadAt < STREAM_RELOAD_COOLDOWN_MS) {
    return false;
  }

  frame.dataset.lastReloadAt = String(now);
  frame.dataset.mountedAt = String(now);
  frame.dataset.lastVideoProgressAt = String(now);
  frame.dataset.nextGuardAt = String(nextAutoRefreshAt(now));
  frame.dataset.reloadReason = reason;
  delete frame.dataset.lastVideoTime;
  setStreamRefreshing(frame, true);
  frame.src = "about:blank";
  window.setTimeout(() => {
    if (frame.dataset.mounted !== "1") return;
    frame.src = withReloadToken(frame.dataset.src);
  }, 120);
  return true;
}

function inspectLiveFrame(frame, now) {
  try {
    const doc = frame.contentDocument || frame.contentWindow?.document;
    const video = doc?.querySelector("video");
    if (!video) return "missing";
    const currentTime = Number(video.currentTime);
    if (!Number.isFinite(currentTime)) return "missing";

    const lastTime = Number(frame.dataset.lastVideoTime);
    if (!Number.isFinite(lastTime) || currentTime > lastTime + 0.03) {
      frame.dataset.lastVideoTime = String(currentTime);
      frame.dataset.lastVideoProgressAt = String(now);
      return "progress";
    }
    return "stalled";
  } catch (error) {
    return "opaque";
  }
}

function liveFrameHasActiveAi(cameraId, now) {
  const connection = state.trackingSockets.get(cameraId);
  if (!connection || connection.closed) return false;
  if (now - connection.packetReceivedAt > STREAM_AI_ALIVE_MS) return false;
  return Number(connection.cameraFps || 0) > 0;
}

function shouldRefreshLiveFrame(frame, now) {
  const cameraId = frame.dataset.cameraId;
  if (!cameraId || !liveFrameHasActiveAi(cameraId, now)) return false;

  const mountedAt = Number(frame.dataset.mountedAt || now);
  if (now - mountedAt < STREAM_STALL_GRACE_MS) return false;

  const status = inspectLiveFrame(frame, now);
  if (status === "progress") return false;
  if (status === "stalled" || status === "missing") {
    const lastProgressAt = Number(frame.dataset.lastVideoProgressAt || mountedAt);
    return now - lastProgressAt > STREAM_FRAME_STALL_MS;
  }

  const nextGuardAt = Number(frame.dataset.nextGuardAt || mountedAt + STREAM_AUTO_REFRESH_MS);
  return now > nextGuardAt;
}

function checkLiveStreamHealth() {
  if (document.hidden) return;
  const now = performance.now();
  const frames = elements.camerasContainer.querySelectorAll(
    "iframe[data-src][data-mounted='1']",
  );
  for (const frame of frames) {
    if (shouldRefreshLiveFrame(frame, now) && reloadLiveFrame(frame, "watchdog")) {
      return;
    }
  }
}

function startLiveStreamWatchdog() {
  if (streamWatchdogTimer !== null) return;
  streamWatchdogTimer = window.setInterval(
    checkLiveStreamHealth,
    STREAM_WATCHDOG_INTERVAL_MS,
  );
}

// Mỗi luồng là một bộ giải mã video riêng. Mở cả 21 camera cùng lúc làm trình
// duyệt cạn tài nguyên (ERR_INSUFFICIENT_RESOURCES) và KHÔNG ô nào phát được.
// Chỉ giữ các ô đang nhìn thấy, tối đa MAX_LIVE_STREAMS luồng chạy song song.
const MAX_LIVE_STREAMS = 6;
const visibleFrames = new Set();
let liveStreamObserver = null;

function syncLiveStreams() {
  const frames = [...elements.camerasContainer.querySelectorAll("iframe[data-src]")];
  // frames giữ thứ tự DOM nên khi quá tải sẽ ưu tiên các ô ở trên.
  const keep = new Set(frames.filter((frame) => visibleFrames.has(frame)).slice(0, MAX_LIVE_STREAMS));
  for (const frame of frames) {
    const mounted = frame.dataset.mounted === "1";
    if (keep.has(frame) && !mounted) {
      mountLiveFrame(frame);
    } else if (!keep.has(frame) && mounted) {
      unmountLiveFrame(frame);
    }
  }
}

function observeLiveStreams() {
  if (liveStreamObserver) liveStreamObserver.disconnect();
  visibleFrames.clear();
  liveStreamObserver = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (entry.isIntersecting) visibleFrames.add(entry.target);
      else visibleFrames.delete(entry.target);
    }
    syncLiveStreams();
  }, { rootMargin: "150px 0px" });
  elements.camerasContainer
    .querySelectorAll("iframe[data-src]")
    .forEach((frame) => liveStreamObserver.observe(frame));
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

  const shown = orderedCameras();
  elements.camerasContainer.innerHTML = shown.map(cam => {
    const isFile = cam.source_type === 'file';
    let videoStage = '';
    
    if (isFile) {
      const fileName = encodeURIComponent(cam.source_label);
      videoStage = `<video src="/videos/${fileName}" autoplay muted controls playsinline style="width: 100%; height: 100%; object-fit: cover; border-radius: 8px;"></video>
      <div class="video-overlay"><span>Upload</span><span>One-shot</span></div>`;
    } else {
      // Không đặt src ngay: gắn luồng khi ô lọt vào màn hình (xem observeLiveStreams).
      videoStage = `<iframe id="frame-${cam.id}" data-camera-id="${escapeHtml(cam.id)}" data-src="${streamPlayerUrl(cam.id)}" title="Luồng camera WebRTC" allow="autoplay; fullscreen"></iframe>
          <div class="video-overlay"><span>WebRTC</span><span>Độ trễ thấp</span></div>`;
    }

    const reloadUrl = isFile ? '' : streamPlayerUrl(cam.id);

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
          ${roiPolygonMarkup(cam)}
          ${ignorePolygonMarkup(cam)}
          <div class="tracking-container" id="tracking-${escapeHtml(cam.id)}" aria-hidden="true">
            <div class="tracking-summary is-idle">Đang chờ dữ liệu AI</div>
          </div>
          <div class="fps-metrics" id="tracking-fps-${escapeHtml(cam.id)}"></div>
        </div>
      </article>`;
  }).join("");
  observeLiveStreams();
  startLiveStreamWatchdog();
  startTrackingSockets();
  const empty = document.querySelector("#cameras-empty");
  if (empty) empty.hidden = shown.length > 0;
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

/** Chỉ đổ danh sách NVR vào ô chọn của form thêm camera.
 *  Toàn bộ phần quản lý NVR đã chuyển sang trang riêng /nvr (nvr.js). */
async function loadNvrOptions() {
  if (!elements.cameraNvrSelect) return;
  try {
    const nvrs = await request("/api/nvrs");
    const previous = elements.cameraNvrSelect.value;
    elements.cameraNvrSelect.innerHTML =
      '<option value="">Chọn NVR...</option>' +
      nvrs.map((n) => `<option value="${n.id}">${escapeHtml(n.name)}</option>`).join("");
    elements.cameraNvrSelect.value = previous;
  } catch (err) {
    console.error("Không tải được danh sách NVR", err);
  }
}

loadNvrOptions();

const onlyAiBtn = document.querySelector("#only-ai-btn");
if (onlyAiBtn)
  onlyAiBtn.addEventListener("click", () => {
    state.onlyAi = !state.onlyAi;
    onlyAiBtn.setAttribute("aria-pressed", String(state.onlyAi));
    saveViewPrefs();
    loadCameras().catch((error) => showToast(error.message, true));
  });

const showRoiBtn = document.querySelector("#show-roi-btn");
if (showRoiBtn)
  showRoiBtn.addEventListener("click", () => {
    state.showRoi = !state.showRoi;
    showRoiBtn.setAttribute("aria-pressed", String(state.showRoi));
    saveViewPrefs();
    // Chỉ ẩn/hiện lớp phủ, KHÔNG vẽ lại danh sách: vẽ lại thay mới iframe nên
    // mọi luồng video sẽ nháy một lượt.
    document.querySelectorAll(".tile-roi, .tile-ignore").forEach((svg) => {
      svg.hidden = !state.showRoi;
    });
  });

const cameraSortSelect = document.querySelector("#camera-sort");
if (cameraSortSelect)
  cameraSortSelect.addEventListener("change", () => {
    state.sort = cameraSortSelect.value;
    saveViewPrefs();
    loadCameras().catch((error) => showToast(error.message, true));
  });

loadViewPrefs();
if (onlyAiBtn) onlyAiBtn.setAttribute("aria-pressed", String(state.onlyAi));
if (showRoiBtn) showRoiBtn.setAttribute("aria-pressed", String(state.showRoi));
if (cameraSortSelect) cameraSortSelect.value = state.sort;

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
    if (frame) reloadLiveFrame(frame, "manual");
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
// setInterval bắn theo đồng hồ, KHÔNG chờ vòng trước xong. Mỗi vòng pollQueue
// là 21 yêu cầu (một cho mỗi camera), nên khi máy bận các vòng chồng lên nhau
// và trang tự bóp nghẹt mình: đo được ~32 yêu cầu/giây, đủ làm nghẽn khâu
// chuyển tiếp cổng của Docker khiến tài nguyên trình phát video không tới nơi.
// Chạy nối tiếp — xong vòng này mới hẹn vòng sau — và ngưng khi trang bị ẩn.
function schedulePoll(fn, delayMs) {
  const tick = async () => {
    if (!document.hidden) {
      try { await fn(); } catch (error) { /* vòng sau thử lại */ }
    }
    window.setTimeout(tick, delayMs);
  };
  window.setTimeout(tick, delayMs);
}

schedulePoll(refreshAll, 5000);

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
            <img style="width: 100%; height: auto; display: block; aspect-ratio: 16/9; object-fit: cover; cursor: zoom-in;" />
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
schedulePoll(pollQueue, 1000);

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
schedulePoll(pollUnrecognized, 2000);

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

// Ba nơi có ảnh bấm xem được: hàng chờ, ảnh kết quả, xe không đọc được biển.
const LIGHTBOX_SOURCES =
  "#queue-container img, .event-scene img, #unread-container img";

function openLightbox(src) {
  lightboxImg.src = src;
  resetLightbox();
  lightbox.classList.add("show");
}

function closeLightbox() {
  lightbox.classList.remove("show");
  lightbox.classList.remove("is-dragging");
  isDragging = false;
}

document.addEventListener("click", (e) => {
  if (e.target.closest(".lightbox-close") || e.target === lightbox) {
    closeLightbox();
    return;
  }
  const img = e.target.closest(LIGHTBOX_SOURCES);
  if (img && img.getAttribute("src")) openLightbox(img.src);
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && lightbox.classList.contains("show")) closeLightbox();
});

// Bấm đúp để đặt lại — sau khi phóng to sâu rất dễ lạc, cuộn ngược về mệt hơn.
lightboxImg.addEventListener("dblclick", (e) => {
  e.preventDefault();
  resetLightbox();
});

lightboxImg.addEventListener(
  "wheel",
  (e) => {
    e.preventDefault();
    const truoc = scale;
    // Nhân theo tỉ lệ chứ không cộng: cộng cố định 0,1 làm bước nhảy ở mức
    // phóng to cao bé tí còn ở mức thấp thì giật.
    const sau = Math.max(1, Math.min(truoc * (e.deltaY < 0 ? 1.15 : 1 / 1.15), 16));
    if (sau === truoc) return;
    // Neo phép phóng vào CON TRỎ, không phải tâm ảnh. Phóng quanh tâm sẽ đẩy
    // biển số ra khỏi màn hình đúng lúc đang muốn nhìn nó.
    const r = lightboxImg.getBoundingClientRect();
    const cx = e.clientX - (r.left + r.width / 2);
    const cy = e.clientY - (r.top + r.height / 2);
    const k = sau / truoc;
    translateX += cx - cx * k;
    translateY += cy - cy * k;
    scale = sau;
    updateTransform();
  },
  { passive: false },
);

lightboxImg.addEventListener("mousedown", (e) => {
  e.preventDefault();
  isDragging = true;
  lightbox.classList.add("is-dragging");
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
  lightbox.classList.remove("is-dragging");
});

// Cảm ứng: một ngón để kéo, hai ngón để phóng. Không có phần này thì trên
// điện thoại/máy tính bảng chỉ xem được ảnh vừa màn hình.
let chamTruoc = null;

function khoangCach(t) {
  return Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
}

lightboxImg.addEventListener(
  "touchstart",
  (e) => {
    const t = e.touches;
    chamTruoc =
      t.length === 2
        ? { d: khoangCach(t), x: (t[0].clientX + t[1].clientX) / 2, y: (t[0].clientY + t[1].clientY) / 2 }
        : { x: t[0].clientX, y: t[0].clientY };
  },
  { passive: true },
);

lightboxImg.addEventListener(
  "touchmove",
  (e) => {
    if (!chamTruoc) return;
    e.preventDefault();
    const t = e.touches;
    if (t.length === 2 && chamTruoc.d) {
      const d = khoangCach(t);
      const truoc = scale;
      scale = Math.max(1, Math.min(truoc * (d / chamTruoc.d), 16));
      chamTruoc.d = d;
    } else if (t.length === 1) {
      translateX += t[0].clientX - chamTruoc.x;
      translateY += t[0].clientY - chamTruoc.y;
      chamTruoc.x = t[0].clientX;
      chamTruoc.y = t[0].clientY;
    }
    updateTransform();
  },
  { passive: false },
);

lightboxImg.addEventListener("touchend", () => { chamTruoc = null; }, { passive: true });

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

