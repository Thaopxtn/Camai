/* Tường video phòng trực.
 *
 * Hai ràng buộc định hình toàn bộ mã dưới đây:
 *
 * 1. DI CHUYỂN <iframe> TRONG DOM LÀM NẠP LẠI LUỒNG. Nên mỗi camera có đúng
 *    một ô nằm cố định trong #stage từ lúc tạo tới lúc rời trang; đổi trang hay
 *    đổi bố cục chỉ đổi `order` và `hidden`, không bao giờ appendChild lại.
 * 2. MỖI LUỒNG LÀ MỘT BỘ GIẢI MÃ VIDEO. Chỉ camera của trang hiện tại mới được
 *    gắn src; rời trang là trả về about:blank và đóng WebSocket bám xe, nếu
 *    không trình duyệt cạn tài nguyên và KHÔNG ô nào phát được.
 *
 * Trình phát nối thẳng go2rtc, không qua proxy của backend — xem chú thích
 * trong docker-compose.yml.
 */

const GO2RTC_ORIGIN = `${location.protocol}//${location.hostname}:1984`;
const STREAM_WATCHDOG_INTERVAL_MS = 5000;
const STREAM_STALL_GRACE_MS = 12000;
const STREAM_FRAME_STALL_MS = 10000;
const STREAM_AUTO_REFRESH_MS = 120000;
const STREAM_AUTO_REFRESH_JITTER_MS = 60000;
const STREAM_RELOAD_COOLDOWN_MS = 45000;
const STREAM_AI_ALIVE_MS = 6000;

const LAYOUTS = [
  { key: "grid-4", kind: "grid", cols: 2, rows: 2, span: 1, slots: 4, label: "2×2" },
  { key: "grid-9", kind: "grid", cols: 3, rows: 3, span: 1, slots: 9, label: "3×3" },
  { key: "grid-12", kind: "grid", cols: 4, rows: 3, span: 1, slots: 12, label: "4×3" },
  { key: "grid-16", kind: "grid", cols: 4, rows: 4, span: 1, slots: 16, label: "4×4" },
  // Ô ưu tiên chiếm khối span×span, phần còn lại lấp quanh:
  // sức chứa = cols*rows - span² + 1.
  // Nhãn ngắn: đây là thanh hẹp trên màn hình treo tường. Ý nghĩa đầy đủ nằm ở
  // thuộc tính title của nút.
  { key: "spot-6", kind: "spot", cols: 3, rows: 3, span: 2, slots: 6, label: "1+5" },
  { key: "spot-8", kind: "spot", cols: 4, rows: 4, span: 3, slots: 8, label: "1+7" },
];

const DWELL_MS = 20000;
const IDLE_CURSOR_MS = 4000;
// Khung bám xe tới ở 2 Hz nhưng video chạy 25 Hz. Dự đoán vị trí theo vận tốc
// giữa hai gói để khung không giật; quá mốc này thì dừng, thà đứng yên còn hơn
// trôi sai chỗ.
// Trần ngoại suy. Với công thức đã sửa, giá trị thật hiếm khi vượt ~0,4s;
// trần này chỉ để hộp khỏi trôi xa khi luồng dữ liệu đứt. Khớp với
// TRACKING_MAX_SOURCE_AGE_SECONDS ở app.js.
const MAX_PREDICT_SECONDS = 0.75;

const state = {
  cameras: [],
  health: {},
  layoutKey: "grid-9",
  page: 0,
  heroId: null,
  rotate: true,
  ticker: true,
  onlyAi: false,
  sort: "ten",
  showRoi: false,
};

// Vùng nhận diện mặc định khi camera chưa đặt riêng: 60% dưới khung hình.
// Phải khớp với RecognitionWorker.DEFAULT_ROI_POINTS ở app/worker.py (lý do
// chọn 0,4 ghi ở đó) — lệch nhau thì người trực thấy một vùng còn máy đọc theo
// vùng khác, tức là chỉ báo nói dối.
const DEFAULT_ROI = [[0, 0.4], [1, 0.4], [1, 1], [0, 1]];

const tiles = new Map();      // cameraId -> <article.tile>
const sockets = new Map();    // cameraId -> {ws, motion, raf, ...}
const placeholders = [];
let rotateTimer = null;
let idleTimer = null;
let streamWatchdogTimer = null;

const els = {
  stage: document.getElementById("stage"),
  layoutGroup: document.getElementById("layout-group"),
  pagerCount: document.getElementById("pager-count"),
  pagerDots: document.getElementById("pager-dots"),
  railProgress: document.getElementById("rail-progress"),
  rotateButton: document.getElementById("rotate-button"),
  rotateLabel: document.getElementById("rotate-label"),
  tickerButton: document.getElementById("ticker-button"),
  onlyAiButton: document.getElementById("only-ai-button"),
  roiButton: document.getElementById("roi-button"),
  sortSelect: document.getElementById("sort-select"),
  fullscreenButton: document.getElementById("fullscreen-button"),
  helpButton: document.getElementById("help-button"),
  shortcuts: document.getElementById("shortcuts"),
  ticker: document.getElementById("ticker"),
  tickerStrip: document.getElementById("ticker-strip"),
  tickerTotal: document.getElementById("ticker-total"),
  clock: document.getElementById("clock"),
  todayDate: document.getElementById("today-date"),
  linkDot: document.getElementById("link-dot"),
  onlineCount: document.getElementById("online-count"),
  onlineTotal: document.getElementById("online-total"),
  trackedCount: document.getElementById("tracked-count"),
  todayCount: document.getElementById("today-count"),
};

/* ---------- tiện ích ---------- */

const layoutOf = () =>
  LAYOUTS.find((item) => item.key === state.layoutKey) || LAYOUTS[1];

const number = (value) => Number(value || 0).toLocaleString("vi-VN");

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

function loadSettings() {
  try {
    const saved = JSON.parse(localStorage.getItem("camai-wall") || "{}");
    if (LAYOUTS.some((item) => item.key === saved.layoutKey)) {
      state.layoutKey = saved.layoutKey;
    }
    if (typeof saved.rotate === "boolean") state.rotate = saved.rotate;
    if (typeof saved.ticker === "boolean") state.ticker = saved.ticker;
    if (typeof saved.heroId === "string") state.heroId = saved.heroId;
    if (typeof saved.onlyAi === "boolean") state.onlyAi = saved.onlyAi;
    if (typeof saved.showRoi === "boolean") state.showRoi = saved.showRoi;
    if (typeof saved.sort === "string") state.sort = saved.sort;
  } catch (error) {
    /* cấu hình hỏng thì dùng mặc định */
  }
}

function saveSettings() {
  try {
    localStorage.setItem("camai-wall", JSON.stringify({
      layoutKey: state.layoutKey,
      rotate: state.rotate,
      ticker: state.ticker,
      heroId: state.heroId,
      onlyAi: state.onlyAi,
      showRoi: state.showRoi,
      sort: state.sort,
    }));
  } catch (error) {
    /* chế độ riêng tư chặn localStorage — bỏ qua */
  }
}

async function api(path) {
  const response = await fetch(path, { headers: { Accept: "application/json" } });
  if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`);
  return response.json();
}

// Cùng lý do như app.js: setInterval không chờ vòng trước xong, khi máy bận các
// vòng chồng lên nhau và trang tự bóp nghẹt mình.
const polls = [];

function schedulePoll(fn, delayMs) {
  polls.push(fn);
  const tick = async () => {
    if (!document.hidden) {
      try { await fn(); } catch (error) { /* vòng sau thử lại */ }
    }
    window.setTimeout(tick, delayMs);
  };
  tick();
}

// Tab bị ẩn thì bỏ qua vòng thăm dò, nên lúc quay lại số liệu đang cũ tới cả
// chu kỳ. Làm mới ngay thay vì bắt người trực nhìn số cũ rồi tự đoán.
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  polls.forEach((fn) => { Promise.resolve(fn()).catch(() => {}); });
});

/* ---------- phân trang ---------- */

// Camera ưu tiên GIỮ NGUYÊN ở ô lớn qua mọi trang; chỉ các ô nhỏ mới xoay vòng.
// Người trực ghim một nút giao thông rồi để phần còn lại tự chạy.
/** Thứ hạng dùng để sắp xếp theo trạng thái: nhỏ hơn = cần chú ý hơn. */
function troubleRank(camera) {
  const status = state.health[camera.id];
  if (!status) return 3;
  if (!status.enabled) return 4;
  if (!status.running || !status.stream_connected) return 0;
  if (status.last_error || Number(status.fps?.cam || 0) < 1) return 1;
  return 2;
}

/** Danh sách camera SAU khi lọc và sắp xếp — mọi thứ phân trang đi qua đây. */
function orderedCameras() {
  const list = state.onlyAi
    ? state.cameras.filter((camera) => camera.enabled !== false)
    : state.cameras.slice();

  const byName = (a, b) => a.name.localeCompare(b.name, "vi");
  if (state.sort === "vitri") {
    list.sort((a, b) => (a.location || "").localeCompare(b.location || "", "vi") || byName(a, b));
  } else if (state.sort === "loi") {
    // Camera hỏng lên đầu: người trực cần thấy chỗ mất hình trước tiên.
    list.sort((a, b) => troubleRank(a) - troubleRank(b) || byName(a, b));
  } else if (state.sort === "xe") {
    const tracked = (c) => Number(state.health[c.id]?.tracked_vehicles || 0);
    list.sort((a, b) => tracked(b) - tracked(a) || byName(a, b));
  } else {
    list.sort(byName);
  }
  return list;
}

function heroCamera() {
  const list = orderedCameras();
  if (!list.length) return null;
  return list.find((cam) => cam.id === state.heroId) || list[0];
}

function pageSize() {
  const layout = layoutOf();
  return layout.kind === "spot" ? Math.max(1, layout.slots - 1) : layout.slots;
}

function pagedCameras() {
  const layout = layoutOf();
  if (layout.kind !== "spot") return orderedCameras();
  const hero = heroCamera();
  return orderedCameras().filter((cam) => cam.id !== hero?.id);
}

function pageCount() {
  return Math.max(1, Math.ceil(pagedCameras().length / pageSize()));
}

/** Danh sách camera của trang hiện tại, ô ưu tiên (nếu có) đứng đầu. */
function visibleCameras() {
  const layout = layoutOf();
  const rest = pagedCameras();
  const size = pageSize();
  const page = Math.min(state.page, pageCount() - 1);
  const slice = rest.slice(page * size, page * size + size);
  if (layout.kind !== "spot") return slice;
  const hero = heroCamera();
  return hero ? [hero, ...slice] : slice;
}

/* ---------- dựng ô ---------- */

function buildTile(camera) {
  const tile = document.createElement("article");
  tile.className = "tile";
  tile.dataset.cameraId = camera.id;
  tile.dataset.state = "off";

  const frame = document.createElement("iframe");
  frame.className = "tile-frame";
  frame.title = `Luồng trực tiếp ${camera.name}`;
  frame.allow = "autoplay; fullscreen";
  frame.dataset.cameraId = camera.id;
  frame.dataset.src = streamPlayerUrl(camera.id);
  tile.appendChild(frame);

  // Vùng nhận diện vẽ bằng SVG kéo giãn theo ô: nó chỉ để người trực THẤY
  // phạm vi máy đang đọc, không cần chính xác tới pixel như khung bám xe.
  const roi = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  roi.setAttribute("class", "tile-roi");
  roi.setAttribute("viewBox", "0 0 100 100");
  roi.setAttribute("preserveAspectRatio", "none");
  const shape = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
  roi.appendChild(shape);
  tile.appendChild(roi);

  const overlay = document.createElement("div");
  overlay.className = "tile-overlay";
  tile.appendChild(overlay);

  const head = document.createElement("div");
  head.className = "tile-head";
  const index = document.createElement("span");
  index.className = "tile-index";
  const name = document.createElement("span");
  name.className = "tile-name";
  name.textContent = camera.name;
  const place = document.createElement("span");
  place.className = "tile-place";
  place.textContent = camera.location || "";
  head.append(index, name, place);
  tile.appendChild(head);

  const foot = document.createElement("div");
  foot.className = "tile-foot";
  const count = document.createElement("span");
  count.className = "tile-count";
  count.textContent = "-- xe";
  const fps = document.createElement("span");
  fps.className = "tile-fps";
  fps.textContent = "--";
  foot.append(count, fps);
  tile.appendChild(foot);

  const pin = document.createElement("button");
  pin.className = "tile-pin";
  pin.type = "button";
  pin.title = `Đưa ${camera.name} lên ô ưu tiên`;
  pin.setAttribute("aria-label", `Đưa ${camera.name} lên ô ưu tiên`);
  pin.addEventListener("click", () => promote(camera.id));
  tile.appendChild(pin);

  return tile;
}

function ensureTiles() {
  const known = new Set(state.cameras.map((cam) => cam.id));
  for (const [id, tile] of tiles) {
    if (known.has(id)) continue;
    unmount(id);
    tile.remove();
    tiles.delete(id);
  }
  state.cameras.forEach((camera) => {
    if (tiles.has(camera.id)) return;
    const tile = buildTile(camera);
    tiles.set(camera.id, tile);
    els.stage.appendChild(tile);
  });
}

function syncPlaceholders(emptySlots, startOrder) {
  while (placeholders.length < emptySlots) {
    const tile = document.createElement("div");
    tile.className = "tile is-empty";
    const label = document.createElement("span");
    label.textContent = "Trống";
    tile.appendChild(label);
    placeholders.push(tile);
    els.stage.appendChild(tile);
  }
  placeholders.forEach((tile, index) => {
    const used = index < emptySlots;
    tile.hidden = !used;
    tile.style.order = String(startOrder + index);
  });
}

/* ---------- luồng video ---------- */

function setTileRefreshing(tile, refreshing) {
  if (!tile) return;
  const frame = tile.querySelector(".tile-frame");
  const previousTimer = Number(frame?.dataset.refreshTimer || 0);
  if (previousTimer) window.clearTimeout(previousTimer);

  tile.classList.toggle("is-refreshing-stream", refreshing);
  if (!frame) return;
  if (!refreshing) {
    delete frame.dataset.refreshTimer;
    return;
  }

  frame.dataset.refreshTimer = String(window.setTimeout(() => {
    tile.classList.remove("is-refreshing-stream");
    delete frame.dataset.refreshTimer;
  }, 1800));
}

function mountTileFrame(frame) {
  const now = performance.now();
  frame.dataset.mounted = "1";
  frame.dataset.mountedAt = String(now);
  frame.dataset.lastReloadAt = String(now);
  frame.dataset.lastVideoProgressAt = String(now);
  frame.dataset.nextGuardAt = String(nextAutoRefreshAt(now));
  delete frame.dataset.lastVideoTime;
  frame.src = withReloadToken(frame.dataset.src);
}

function unmountTileFrame(tile, frame) {
  delete frame.dataset.mounted;
  delete frame.dataset.mountedAt;
  delete frame.dataset.lastReloadAt;
  delete frame.dataset.lastVideoProgressAt;
  delete frame.dataset.nextGuardAt;
  delete frame.dataset.lastVideoTime;
  delete frame.dataset.reloadReason;
  frame.src = "about:blank";
  setTileRefreshing(tile, false);
}

function reloadTileFrame(frame, reason = "watchdog") {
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
  setTileRefreshing(frame.closest(".tile"), true);
  frame.src = "about:blank";
  window.setTimeout(() => {
    if (frame.dataset.mounted !== "1") return;
    frame.src = withReloadToken(frame.dataset.src);
  }, 120);
  return true;
}

function inspectTileFrame(frame, now) {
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

function tileFrameHasActiveAi(cameraId, now) {
  const connection = sockets.get(cameraId);
  if (!connection || connection.closed) return false;
  if (now - connection.receivedAt > STREAM_AI_ALIVE_MS) return false;
  return Number(connection.cameraFps || 0) > 0;
}

function shouldRefreshTileFrame(frame, now) {
  const cameraId = frame.dataset.cameraId;
  if (!cameraId || !tileFrameHasActiveAi(cameraId, now)) return false;

  const mountedAt = Number(frame.dataset.mountedAt || now);
  if (now - mountedAt < STREAM_STALL_GRACE_MS) return false;

  const status = inspectTileFrame(frame, now);
  if (status === "progress") return false;
  if (status === "stalled" || status === "missing") {
    const lastProgressAt = Number(frame.dataset.lastVideoProgressAt || mountedAt);
    return now - lastProgressAt > STREAM_FRAME_STALL_MS;
  }

  const nextGuardAt = Number(frame.dataset.nextGuardAt || mountedAt + STREAM_AUTO_REFRESH_MS);
  return now > nextGuardAt;
}

function checkTileStreamHealth() {
  if (document.hidden) return;
  const now = performance.now();
  for (const tile of tiles.values()) {
    if (tile.hidden) continue;
    const frame = tile.querySelector(".tile-frame[data-mounted='1']");
    if (frame && shouldRefreshTileFrame(frame, now)) {
      if (reloadTileFrame(frame, "watchdog")) return;
    }
  }
}

function startStreamWatchdog() {
  if (streamWatchdogTimer !== null) return;
  streamWatchdogTimer = window.setInterval(
    checkTileStreamHealth,
    STREAM_WATCHDOG_INTERVAL_MS,
  );
}

function mount(cameraId) {
  const tile = tiles.get(cameraId);
  if (!tile) return;
  const frame = tile.querySelector(".tile-frame");
  if (frame.dataset.mounted === "1") return;
  mountTileFrame(frame);
  openTracking(cameraId);
}

function unmount(cameraId) {
  const tile = tiles.get(cameraId);
  if (!tile) return;
  const frame = tile.querySelector(".tile-frame");
  if (frame.dataset.mounted === "1") {
    unmountTileFrame(tile, frame);
  }
  closeTracking(cameraId);
  tile.querySelectorAll(".track-box").forEach((box) => box.remove());
}

/* ---------- khung bám xe ---------- */

function openTracking(cameraId) {
  if (sockets.has(cameraId)) return;
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(
    `${scheme}//${location.host}/api/cameras/${cameraId}/tracking`,
  );
  const connection = {
    socket,
    motion: new Map(),
    raf: null,
    receivedAt: 0,
    lead: 0,
    pipeline: 0,
    cameraFps: 0,
    closed: false,
  };
  sockets.set(cameraId, connection);

  socket.onmessage = (event) => {
    try {
      drawTracking(cameraId, JSON.parse(event.data));
    } catch (error) {
      /* gói hỏng thì bỏ qua, gói sau sẽ vẽ lại */
    }
  };
  socket.onclose = () => {
    if (connection.closed) return;
    sockets.delete(cameraId);
    // Chỉ nối lại khi camera vẫn đang hiển thị.
    if (tiles.get(cameraId)?.hidden === false) {
      window.setTimeout(() => openTracking(cameraId), 2000);
    }
  };
}

function closeTracking(cameraId) {
  const connection = sockets.get(cameraId);
  if (!connection) return;
  connection.closed = true;
  if (connection.raf !== null) window.cancelAnimationFrame(connection.raf);
  try { connection.socket.close(); } catch (error) { /* đã đóng */ }
  sockets.delete(cameraId);
}

function drawTracking(cameraId, data) {
  const tile = tiles.get(cameraId);
  const connection = sockets.get(cameraId);
  if (!tile || !connection || tile.hidden) return;
  const overlay = tile.querySelector(".tile-overlay");

  const sourceWidth = Number(data.width);
  const sourceHeight = Number(data.height);
  const objects = Array.isArray(data.objects) ? data.objects : [];
  const boxWidth = overlay.clientWidth;
  const boxHeight = overlay.clientHeight;
  if (sourceWidth <= 0 || sourceHeight <= 0 || boxWidth <= 0 || boxHeight <= 0) return;

  // Trình phát dùng object-fit: contain nên phải khớp đúng hộp thư đen hai bên.
  const scale = Math.min(boxWidth / sourceWidth, boxHeight / sourceHeight);
  const offsetX = (boxWidth - sourceWidth * scale) / 2;
  const offsetY = (boxHeight - sourceHeight * scale) / 2;

  const stamp = Number(data.captured_at || data.ts);
  connection.receivedAt = performance.now();
  connection.lead = Math.min(1, Math.max(0, Number(data.video_lead_seconds) || 0));
  connection.cameraFps = Number(data.fps?.cam || 0);
  // Hiệu HAI MỐC CÙNG PHÍA MÁY CHỦ — không trộn đồng hồ trình duyệt vào.
  const processed = Number(data.processed_at);
  connection.pipeline = (
    Number.isFinite(stamp) && Number.isFinite(processed)
      ? Math.min(MAX_PREDICT_SECONDS, Math.max(0, processed - stamp))
      : 0
  );

  const existing = new Map(
    Array.from(overlay.querySelectorAll(".track-box"))
      .map((element) => [element.dataset.trackId, element]),
  );
  const alive = new Set();

  objects.forEach((object) => {
    if (!Array.isArray(object.box) || object.box.length !== 4) return;
    const [x1, y1, x2, y2] = object.box.map(Number);
    if (![x1, y1, x2, y2].every(Number.isFinite)) return;
    const trackId = String(object.track_id || "");
    if (!trackId) return;
    alive.add(trackId);

    const centerX = (x1 + x2) / 2;
    const centerY = (y1 + y2) / 2;
    const previous = connection.motion.get(trackId);
    let velocityX = previous?.velocityX || 0;
    let velocityY = previous?.velocityY || 0;
    if (previous && Number.isFinite(stamp)
      && stamp > previous.stamp && stamp - previous.stamp < 2) {
      const elapsed = stamp - previous.stamp;
      velocityX = velocityX * 0.2 + ((centerX - previous.centerX) / elapsed) * 0.8;
      velocityY = velocityY * 0.2 + ((centerY - previous.centerY) / elapsed) * 0.8;
    }
    connection.motion.set(trackId, { centerX, centerY, stamp, velocityX, velocityY });

    let box = existing.get(trackId);
    if (!box) {
      box = document.createElement("div");
      box.className = "track-box";
      box.dataset.trackId = trackId;
      const label = document.createElement("span");
      label.className = "track-label";
      box.appendChild(label);
      overlay.appendChild(box);
    }

    const width = Math.max(2, (x2 - x1) * scale);
    const height = Math.max(2, (y2 - y1) * scale);
    box.style.left = `${offsetX + x1 * scale}px`;
    box.style.top = `${offsetY + y1 * scale}px`;
    box.style.width = `${width}px`;
    box.style.height = `${height}px`;
    box.dataset.velocityX = String(velocityX * scale);
    box.dataset.velocityY = String(velocityY * scale);
    box.classList.toggle("is-predicted", Boolean(object.predicted));
    box.classList.toggle("is-compact", width < 46 || height < 30);

    const score = Number(object.score);
    const suffix = Number.isFinite(score) ? ` ${Math.round(score * 100)}%` : "";
    const category = String(object.category || "Phương tiện");
    box.querySelector(".track-label").textContent = box.classList.contains("is-compact")
      ? `${category} · ${trackId}`
      : `${object.label || `${category} ${trackId}`}${suffix}`;
  });

  existing.forEach((box, trackId) => {
    if (alive.has(trackId)) return;
    box.remove();
    connection.motion.delete(trackId);
  });

  if (connection.raf !== null) window.cancelAnimationFrame(connection.raf);
  connection.raf = window.requestAnimationFrame(() => predict(cameraId));
}

function predict(cameraId) {
  const tile = tiles.get(cameraId);
  const connection = sockets.get(cameraId);
  if (!tile || !connection || tile.hidden) return;
  const elapsed = (performance.now() - connection.receivedAt) / 1000;
  // Cùng công thức với trang trực tiếp (xem app.js): đẩy hộp tới trước đúng
  // bằng độ trễ đường AI cộng thời gian gói đã nằm đây, trừ đi độ trễ của
  // chính luồng video. Trước đây chỗ này dùng `lead` THAY CHO độ trễ đường AI
  // — tình cờ gần đúng vì 0,45s xấp xỉ độ trễ thật ~0,35s, nhưng nó sẽ sai
  // ngay khi độ trễ đổi (thêm camera, GPU bận hơn) và không bù được gì.
  const seconds = Math.min(
    MAX_PREDICT_SECONDS,
    Math.max(0, connection.pipeline + elapsed - connection.lead),
  );
  tile.querySelectorAll(".track-box").forEach((box) => {
    const velocityX = Number(box.dataset.velocityX || 0);
    const velocityY = Number(box.dataset.velocityY || 0);
    box.style.transform =
      `translate(${velocityX * seconds}px, ${velocityY * seconds}px)`;
  });
  connection.raf = seconds < MAX_PREDICT_SECONDS
    ? window.requestAnimationFrame(() => predict(cameraId))
    : null;
}

/* ---------- kết xuất ---------- */

function render() {
  const layout = layoutOf();
  els.stage.dataset.kind = layout.kind;
  els.stage.style.setProperty("--cols", String(layout.cols));
  els.stage.style.setProperty("--rows", String(layout.rows));
  els.stage.style.setProperty("--span", String(layout.span));

  const pages = pageCount();
  if (state.page > pages - 1) state.page = 0;

  const visible = visibleCameras();
  const visibleIds = new Set(visible.map((camera) => camera.id));

  for (const [id, tile] of tiles) {
    if (visibleIds.has(id)) continue;
    tile.hidden = true;
    tile.classList.remove("is-hero");
    unmount(id);
  }

  visible.forEach((camera, index) => {
    const tile = tiles.get(camera.id);
    if (!tile) return;
    const isHero = layout.kind === "spot" && index === 0;
    tile.hidden = false;
    tile.style.order = String(index);
    tile.classList.toggle("is-hero", isHero);

    const head = tile.querySelector(".tile-head");
    let flag = head.querySelector(".tile-hero-flag");
    if (isHero && !flag) {
      flag = document.createElement("span");
      flag.className = "tile-hero-flag";
      flag.textContent = "Ưu tiên";
      head.appendChild(flag);
    } else if (!isHero && flag) {
      flag.remove();
    }

    // Số thứ tự là VỊ TRÍ TRÊN TƯỜNG, khớp với phím 1-9 để gọi lên ô ưu tiên.
    tile.querySelector(".tile-index").textContent = String(index + 1).padStart(2, "0");
    drawTileRoi(tile, camera);
    mount(camera.id);
  });

  const used = layout.kind === "spot"
    ? (visible.length - 1) + layout.span * layout.span
    : visible.length;
  syncPlaceholders(Math.max(0, layout.cols * layout.rows - used), visible.length);

  renderPager(pages);
  applyHealth();
  restartRotation();
}

function drawTileRoi(tile, camera) {
  const svg = tile.querySelector(".tile-roi");
  if (!svg) return;
  svg.hidden = !state.showRoi;
  if (!state.showRoi) return;
  const points =
    Array.isArray(camera.roi_polygon) && camera.roi_polygon.length >= 3
      ? camera.roi_polygon
      : DEFAULT_ROI;
  const riêng = points !== DEFAULT_ROI;
  svg.classList.toggle("is-default", !riêng);
  svg
    .querySelector("polygon")
    .setAttribute(
      "points",
      points.map(([x, y]) => `${x * 100},${y * 100}`).join(" "),
    );
}

function renderPager(pages) {
  els.pagerCount.textContent = `${state.page + 1}/${pages}`;
  if (els.pagerDots.childElementCount !== pages) {
    els.pagerDots.replaceChildren();
    for (let index = 0; index < pages; index += 1) {
      const dot = document.createElement("button");
      dot.className = "pager-dot";
      dot.type = "button";
      dot.title = `Trang ${index + 1}`;
      dot.setAttribute("aria-label", `Trang ${index + 1}`);
      dot.addEventListener("click", () => goToPage(index));
      els.pagerDots.appendChild(dot);
    }
  }
  Array.from(els.pagerDots.children).forEach((dot, index) => {
    dot.setAttribute("aria-current", index === state.page ? "true" : "false");
  });
}

function applyHealth() {
  let online = 0;
  let tracked = 0;

  state.cameras.forEach((camera) => {
    const status = state.health[camera.id];
    const tile = tiles.get(camera.id);
    if (status?.stream_connected) online += 1;
    tracked += Number(status?.tracked_vehicles || 0);
    if (!tile || tile.hidden) return;

    let level = "off";
    if (status) {
      if (!status.enabled) level = "off";
      else if (!status.running || !status.stream_connected) level = "down";
      else if (status.last_error || Number(status.fps?.cam || 0) < 1) level = "warn";
      else level = "live";
    } else {
      level = "down";
    }
    tile.dataset.state = level;

    const count = tile.querySelector(".tile-count");
    const fps = tile.querySelector(".tile-fps");
    if (level === "down") {
      count.textContent = "Mất luồng";
      fps.textContent = "--";
    } else if (level === "off") {
      count.textContent = "Tắt nhận diện";
      fps.textContent = "--";
    } else {
      count.textContent = `${Number(status.tracked_vehicles || 0)} xe`;
      fps.textContent = `${Number(status.fps?.cam || 0).toFixed(1)} fps`;
    }
  });

  els.onlineCount.childNodes[0].nodeValue = String(online);
  els.onlineTotal.textContent = `/${state.cameras.length}`;
  els.trackedCount.textContent = number(tracked);
  const healthy = state.cameras.length > 0 && online === state.cameras.length;
  els.linkDot.className = "readout-dot"
    + (healthy ? " is-ok" : online === 0 ? " is-down" : "");
}

/* ---------- điều khiển ---------- */

function goToPage(page) {
  const pages = pageCount();
  state.page = ((page % pages) + pages) % pages;
  render();
}

function promote(cameraId) {
  state.heroId = cameraId;
  if (layoutOf().kind !== "spot") {
    state.layoutKey = "spot-6";
    syncLayoutButtons();
  }
  state.page = 0;
  saveSettings();
  render();
}

function setLayout(key) {
  state.layoutKey = key;
  state.page = 0;
  syncLayoutButtons();
  saveSettings();
  render();
}

function syncLayoutButtons() {
  Array.from(els.layoutGroup.children).forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      button.dataset.layout === state.layoutKey ? "true" : "false",
    );
  });
}

function restartRotation() {
  if (rotateTimer !== null) window.clearTimeout(rotateTimer);
  rotateTimer = null;

  const bar = els.railProgress;
  bar.classList.remove("is-running");
  bar.style.transitionDuration = "0ms";
  bar.style.transform = "scaleX(0)";

  if (!state.rotate || pageCount() < 2) return;

  void bar.offsetWidth; // ép trình duyệt nhận mốc 0 trước khi chạy
  bar.classList.add("is-running");
  bar.style.transitionDuration = `${DWELL_MS}ms`;
  bar.style.transform = "scaleX(1)";

  rotateTimer = window.setTimeout(() => goToPage(state.page + 1), DWELL_MS);
}

function setRotate(value) {
  state.rotate = value;
  els.rotateButton.setAttribute("aria-pressed", String(value));
  els.rotateLabel.textContent = value ? "Đang xoay" : "Đã dừng";
  saveSettings();
  restartRotation();
}

function setTicker(value) {
  state.ticker = value;
  els.ticker.hidden = !value;
  els.tickerButton.setAttribute("aria-pressed", String(value));
  saveSettings();
}

function setOnlyAi(value) {
  state.onlyAi = value;
  els.onlyAiButton.setAttribute("aria-pressed", String(value));
  state.page = 0;
  saveSettings();
  render();
}

function setShowRoi(value) {
  state.showRoi = value;
  els.roiButton.setAttribute("aria-pressed", String(value));
  saveSettings();
  render();
}

function setSort(value) {
  state.sort = value;
  els.sortSelect.value = value;
  state.page = 0;
  saveSettings();
  render();
}

function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  else document.documentElement.requestFullscreen().catch(() => {});
}

/* ---------- dữ liệu ---------- */

async function loadCameras() {
  const data = await api("/api/cameras");
  const items = data.items || [];
  const changed = items.length !== state.cameras.length
    || items.some((camera, index) => camera.id !== state.cameras[index]?.id);
  state.cameras = items;
  if (changed) {
    ensureTiles();
    render();
  }
}

async function pollHealth() {
  const data = await api("/api/health");
  state.health = data.recognition || {};
  applyHealth();
}

async function pollStats() {
  const data = await api("/api/stats");
  els.todayCount.textContent = number(data.today);
  els.tickerTotal.textContent = `${number(data.today)} lượt hôm nay`;
}

function timeOf(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "--:--:--"
    : date.toLocaleTimeString("vi-VN", { hour12: false });
}

async function pollEvents() {
  if (!state.ticker) return;
  const data = await api("/api/events?limit=14&offset=0");
  const items = data.items || [];
  if (!items.length) {
    els.tickerStrip.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "ticker-empty",
        textContent: "Chưa có biển số nào được ghi nhận.",
      }),
    );
    return;
  }

  const cards = items.map((event) => {
    const card = document.createElement("article");
    card.className = "plate-card";

    const image = document.createElement("img");
    image.src = event.image_path;
    image.alt = `Ảnh phương tiện biển ${event.display_plate}`;
    image.loading = "lazy";

    const copy = document.createElement("div");
    copy.className = "plate-copy";
    const plate = document.createElement("strong");
    plate.textContent = event.display_plate;
    const where = document.createElement("span");
    where.textContent = event.camera;
    const when = document.createElement("span");
    when.className = "plate-time";
    when.textContent = timeOf(event.captured_at);
    copy.append(plate, where, when);

    card.append(image, copy);
    return card;
  });
  els.tickerStrip.replaceChildren(...cards);
}

function tickClock() {
  const now = new Date();
  els.clock.textContent = now.toLocaleTimeString("vi-VN", { hour12: false });
  els.todayDate.textContent = now.toLocaleDateString("vi-VN", {
    weekday: "short", day: "2-digit", month: "2-digit", year: "numeric",
  });
}

/* ---------- khởi tạo ---------- */

LAYOUTS.forEach((layout) => {
  const button = document.createElement("button");
  button.className = "layout-button";
  button.type = "button";
  button.dataset.layout = layout.key;
  button.textContent = layout.label;
  button.title = layout.kind === "spot"
    ? `Bố cục ưu tiên: 1 ô lớn + ${layout.slots - 1} ô nhỏ`
    : `Lưới đều ${layout.slots} camera mỗi trang`;
  button.addEventListener("click", () => setLayout(layout.key));
  els.layoutGroup.appendChild(button);
});

els.rotateButton.addEventListener("click", () => setRotate(!state.rotate));
els.tickerButton.addEventListener("click", () => setTicker(!state.ticker));
els.onlyAiButton.addEventListener("click", () => setOnlyAi(!state.onlyAi));
els.roiButton.addEventListener("click", () => setShowRoi(!state.showRoi));
els.sortSelect.addEventListener("change", () => setSort(els.sortSelect.value));
els.fullscreenButton.addEventListener("click", toggleFullscreen);
els.helpButton.addEventListener("click", () => { els.shortcuts.hidden = false; });
els.shortcuts.addEventListener("click", () => { els.shortcuts.hidden = true; });

document.addEventListener("keydown", (event) => {
  if (event.target.closest("input, textarea")) return;
  const key = event.key;

  if (key === "Escape") { els.shortcuts.hidden = true; return; }
  if (key === "ArrowRight") { goToPage(state.page + 1); return; }
  if (key === "ArrowLeft") { goToPage(state.page - 1); return; }
  if (key === " ") { event.preventDefault(); setRotate(!state.rotate); return; }
  if (key === "?") { els.shortcuts.hidden = !els.shortcuts.hidden; return; }

  const lower = key.toLowerCase();
  if (lower === "f") { toggleFullscreen(); return; }
  if (lower === "t") { setTicker(!state.ticker); return; }
  if (lower === "a") { setOnlyAi(!state.onlyAi); return; }
  if (lower === "r") { setShowRoi(!state.showRoi); return; }
  if (lower === "l") {
    const index = LAYOUTS.findIndex((item) => item.key === state.layoutKey);
    setLayout(LAYOUTS[(index + 1) % LAYOUTS.length].key);
    return;
  }
  if (key >= "1" && key <= "9") {
    const target = visibleCameras()[Number(key) - 1];
    if (target) promote(target.id);
  }
});

// Con trỏ chuột đứng yên giữa tường video trông như lỗi hiển thị.
function wakeCursor() {
  document.body.classList.remove("is-idle");
  if (idleTimer !== null) window.clearTimeout(idleTimer);
  idleTimer = window.setTimeout(
    () => document.body.classList.add("is-idle"),
    IDLE_CURSOR_MS,
  );
}
document.addEventListener("mousemove", wakeCursor);
wakeCursor();

// Đổi kích thước hoặc vào/ra toàn màn hình làm lệch khung bám xe: xoá đi, gói
// kế tiếp (0,5s sau) sẽ vẽ lại đúng tỉ lệ mới.
window.addEventListener("resize", () => {
  document.querySelectorAll(".track-box").forEach((box) => box.remove());
});

loadSettings();
syncLayoutButtons();
setRotate(state.rotate);
setTicker(state.ticker);
els.onlyAiButton.setAttribute("aria-pressed", String(state.onlyAi));
els.roiButton.setAttribute("aria-pressed", String(state.showRoi));
els.sortSelect.value = state.sort;
tickClock();
window.setInterval(tickClock, 1000);

loadCameras()
  .then(() => {
    startStreamWatchdog();
    schedulePoll(pollHealth, 3000);
    schedulePoll(pollStats, 10000);
    schedulePoll(pollEvents, 5000);
    schedulePoll(loadCameras, 30000);
  })
  .catch((error) => {
    els.pagerCount.textContent = "Không tải được danh sách camera";
    console.error(error);
  });
