/* Trang quản lý NVR & camera.
 *
 * Trước đây khối này nằm trong một hộp thoại của trang điều khiển. Tách ra
 * trang riêng vì bảng camera có ảnh, toạ độ và thao tác hàng loạt — nhồi vào
 * hộp thoại thì nó luôn phải cuộn trong một khung cao 58vh, và chính ràng buộc
 * đó đã đẻ ra lỗi không bấm được các dòng dưới.
 *
 * Tự chứa: chỉ mượn styles.css chung, không phụ thuộc app.js.
 */

const elements = {
  toast: document.querySelector("#toast"),
  nvrForm: document.querySelector("#nvr-form"),
  nvrFormModal: document.querySelector("#nvr-form-modal"),
  addNvrBtn: document.querySelector("#add-nvr-btn"),
};

const icons = {
  location: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a8 8 0 0 0-8 8c0 5.7 8 12 8 12s8-6.3 8-12a8 8 0 0 0-8-8Zm0 11.2A3.2 3.2 0 1 1 12 6a3.2 3.2 0 0 1 0 6.4Z" /></svg>',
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
    } catch (_) { /* giữ nguyên thông báo theo mã trạng thái */ }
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
  document.querySelector("#current-time").textContent =
    now.toLocaleTimeString("vi-VN", { hour12: false });
  document.querySelector("#current-date").textContent =
    now.toLocaleDateString("vi-VN", { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
}
updateClock();
window.setInterval(updateClock, 1000);

// NVR Logic
// ============ Quản lý NVR & Camera ============
const nvrState = {
  nvrs: [],
  cameras: [],
  health: {},
  expanded: new Set(),
  busy: new Set(),
  thumbs: new Map(),
  thumbLoading: new Set(),
  selected: new Set(),
  mapCameraId: null,
  discovery: { nvrId: null, channels: [], selected: new Set() },
};

const STATUS_LABEL = {
  online: "Trực tuyến",
  offline: "Mất kết nối",
  unauthorized: "Sai đăng nhập",
  unknown: "Chưa rõ",
};

function statusTag(status) {
  const key = STATUS_LABEL[status] ? status : "unknown";
  return `<span class="status-tag ${key}"><i></i>${STATUS_LABEL[key]}</span>`;
}

function renderNvrStats() {
  const el = document.querySelector("#nvr-stats");
  if (!el) return;
  const online = nvrState.nvrs.filter((n) => n.status === "online").length;
  const total = nvrState.cameras.length;
  // Số camera THỰC SỰ có luồng đáng giá hơn số camera đã khai báo: cái sau
  // không đổi khi hệ thống hỏng, nên nhìn vào không biết có chuyện gì.
  const streaming = nvrState.cameras.filter(
    (c) => nvrState.health[c.id]?.stream_connected,
  ).length;
  const broken = total - streaming;
  el.innerHTML = `
    <div class="nvr-stat"><b>${nvrState.nvrs.length}</b><span>Đầu ghi NVR</span></div>
    <div class="nvr-stat"><b>${online}</b><span>NVR trực tuyến</span></div>
    <div class="nvr-stat"><b>${streaming}/${total}</b><span>Camera có luồng</span></div>
    <div class="nvr-stat"><b>${broken}</b><span>Camera cần xem lại</span></div>`;
}

/** Trạng thái SỐNG của camera, lấy từ /api/health chứ không phải cờ trong DB.
 *  Cờ "AI: Bật" chỉ nói ý định; nó vẫn xanh khi luồng đã chết từ lâu. */
function cameraStateOf(cameraId) {
  const status = nvrState.health[cameraId];
  if (!status) return { key: "off", label: "Chưa chạy" };
  if (!status.enabled) return { key: "off", label: "Đã tắt AI" };
  if (!status.running || !status.stream_connected) return { key: "down", label: "Mất luồng" };
  const fps = Number(status.fps?.cam || 0);
  if (status.last_error || fps < 1) return { key: "warn", label: "Chập chờn" };
  return { key: "live", label: `${fps.toFixed(1)} fps` };
}

function cameraRow(c) {
  const on = c.enabled !== false;
  const state = cameraStateOf(c.id);
  const cached = nvrState.thumbs.get(c.id);
  const stream = escapeHtml(c.stream_key || c.source_label || "");
  const picked = nvrState.selected.has(c.id);
  const hasPin = Number.isFinite(c.latitude) && Number.isFinite(c.longitude);
  const hasRoi = Array.isArray(c.roi_polygon) && c.roi_polygon.length >= 3;
  return `<tr class="${picked ? "is-picked" : ""}">
    <td class="pick-cell">
      <input type="checkbox" class="pick-box" data-act="pick" data-id="${c.id}" ${picked ? "checked" : ""}
        aria-label="Chọn ${escapeHtml(c.name)}">
    </td>
    <td>
      <div class="cam-cell">
        <div class="cam-thumb ${cached ? "" : "is-empty"}" data-thumb="${c.id}">${
          cached ? `<img src="${cached}" alt="Ảnh hiện tại từ ${escapeHtml(c.name)}">` : ""
        }</div>
        <div>
          <div>${escapeHtml(c.name)}</div>
          <div class="sub">${stream} · ${c.quality === "sub" ? "luồng phụ" : "luồng chính"}</div>
        </div>
      </div>
    </td>
    <td>${c.channel ?? "-"}</td>
    <td>
      <span class="cam-loc">${icons.location}${escapeHtml(c.location)}</span>
      <div class="cam-pin ${hasPin ? "has" : ""}">${
        hasPin ? `${c.latitude.toFixed(5)}, ${c.longitude.toFixed(5)}` : "chưa có toạ độ"
      }</div>
    </td>
    <td><span class="cam-state ${state.key}"><i></i>${state.label}</span></td>
    <td><span class="ai-tag ${on ? "on" : "off"}">${on ? "Bật" : "Tắt"}</span></td>
    <td style="white-space: nowrap;">
      <button type="button" data-act="roi-cam" data-id="${c.id}" title="${
        hasRoi ? "Vùng nhận diện riêng — bấm để sửa" : "Đang dùng vùng mặc định (60% dưới khung hình)"
      }">Vùng${hasRoi ? " ✓" : ""}</button>
      <button type="button" data-act="map-cam" data-id="${c.id}" ${hasPin ? "" : "disabled"} title="${hasPin ? "Xem trên bản đồ" : "Chưa có toạ độ — bấm Sửa để thêm"}">Bản đồ</button>
      <button type="button" data-act="edit-cam" data-id="${c.id}">Sửa</button>
      <button type="button" data-act="toggle-cam" data-id="${c.id}" data-on="${on ? 1 : 0}">${on ? "Tắt AI" : "Bật AI"}</button>
      <button type="button" class="danger" data-act="del-cam" data-id="${c.id}" data-name="${escapeHtml(c.name)}">Xóa</button>
    </td>
  </tr>`;
}

/** Ô tích ở đầu bảng chỉ áp cho ĐÚNG các camera đang hiện trong bảng đó,
 *  không phải toàn bộ hệ thống — người dùng thấy gì thì chọn nấy. */
function camTableHead(scopeIds) {
  const all = scopeIds.length > 0 && scopeIds.every((id) => nvrState.selected.has(id));
  const some = !all && scopeIds.some((id) => nvrState.selected.has(id));
  return `<thead><tr>
    <th class="pick-cell">
      <input type="checkbox" class="pick-box" data-act="pick-all" data-ids="${scopeIds.join(",")}"
        ${all ? "checked" : ""} ${some ? 'data-indeterminate="1"' : ""} aria-label="Chọn tất cả camera trong bảng">
    </th>
    <th>CAMERA</th><th>KÊNH</th><th>VỊ TRÍ</th><th>LUỒNG</th><th>AI</th><th style="width:320px"></th>
  </tr></thead>`;
}

// Mỗi ảnh chụp đi qua go2rtc mất ~2 giây. Bắn cả 19 cái cùng lúc làm đầu ghi
// nghẽn và chính bảng quản lý đứng hình, nên nạp theo lô nhỏ.
const THUMB_BATCH = 3;

async function loadThumbnail(cameraId) {
  nvrState.thumbLoading.add(cameraId);
  try {
    const response = await fetch(`/api/cameras/${cameraId}/snapshot?width=192`);
    if (!response.ok) return;
    const url = URL.createObjectURL(await response.blob());
    nvrState.thumbs.set(cameraId, url);
    const node = document.querySelector(`.cam-thumb[data-thumb="${cameraId}"]`);
    if (node) {
      node.classList.remove("is-empty");
      node.innerHTML = `<img src="${url}" alt="Ảnh hiện tại từ camera">`;
    }
  } catch (error) {
    /* camera chưa có hình — để ô trống, lần làm mới sau thử lại */
  } finally {
    nvrState.thumbLoading.delete(cameraId);
  }
}

async function hydrateThumbnails() {
  const pending = Array.from(document.querySelectorAll(".cam-thumb[data-thumb]"))
    .map((node) => node.dataset.thumb)
    .filter((id) => !nvrState.thumbs.has(id) && !nvrState.thumbLoading.has(id));
  for (let index = 0; index < pending.length; index += THUMB_BATCH) {
    await Promise.all(pending.slice(index, index + THUMB_BATCH).map(loadThumbnail));
  }
}

function clearThumbnails() {
  nvrState.thumbs.forEach((url) => URL.revokeObjectURL(url));
  nvrState.thumbs.clear();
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
    const total = nvr.camera_count || cams.length;
    const streaming = nvr.cameras_streaming || 0;
    const ratio = total > 0 ? streaming / total : 0;
    const healthClass = total === 0 || ratio >= 1 ? "" : ratio > 0 ? "warn" : "down";
    // "Trực tuyến" mà 0/19 camera có hình vẫn là hỏng — nói thẳng tỉ lệ ra.
    const health = total === 0 ? "" : `<div class="nvr-health ${healthClass}">
        <span class="nvr-health-bar"><i style="width:${Math.round(ratio * 100)}%"></i></span>
        <span>${streaming}/${total} camera có luồng</span>
      </div>`;
    const detail = nvr.status_detail
      ? `<div class="nvr-detail ${nvr.status === "online" ? "" : "bad"}">${escapeHtml(nvr.status_detail)}</div>`
      : "";

    const body = !open
      ? ""
      : `<div class="nvr-card-body">
          ${detail}
          ${
            cams.length === 0
              ? `<div class="nvr-empty">Chưa có camera nào. Bấm <strong>Dò kênh</strong> để thêm.</div>`
              : `<div class="cam-table-wrap"><table class="cam-table">
                   ${camTableHead(cams.map((c) => c.id))}
                   <tbody>${cams.map(cameraRow).join("")}</tbody>
                 </table></div>`
          }
        </div>`;

    return `<div class="nvr-card ${open ? "open" : ""}" data-id="${nvr.id}">
      <div class="nvr-card-head" data-act="toggle" data-id="${nvr.id}">
        <span class="nvr-caret">▶</span>
        <div>
          <div class="nvr-card-title">${escapeHtml(nvr.name)}</div>
          <div class="nvr-card-meta">${escapeHtml(nvr.vendor)} • ${escapeHtml(nvr.host)} • HTTP ${nvr.http_port} • RTSP ${nvr.rtsp_port} • ${nvr.camera_count} camera</div>
          ${health}
        </div>
        ${statusTag(nvr.status)}
        <div class="nvr-card-actions">
          <button type="button" data-act="probe" data-id="${nvr.id}" ${busy ? "disabled" : ""}>${busy ? "Đang xử lý…" : "Kiểm tra"}</button>
          <button type="button" data-act="repair" data-id="${nvr.id}" ${busy ? "disabled" : ""} title="Đăng ký lại luồng theo mật khẩu hiện tại, dọn luồng thừa, bật lại camera đã chết">Sửa chữa</button>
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
        <div class="cam-table-wrap"><table class="cam-table">
          ${camTableHead(standalone.map((c) => c.id))}
          <tbody>${standalone.map(cameraRow).join("")}</tbody>
        </table></div>
      </div>
    </div>`);
  }

  list.innerHTML = cards.join("");
  // Trạng thái "chọn một phần" không đặt được bằng thuộc tính HTML.
  list.querySelectorAll('[data-indeterminate="1"]').forEach((box) => {
    box.indeterminate = true;
  });
  renderBulkBar();
  hydrateThumbnails();
}

function renderBulkBar() {
  const bar = document.querySelector("#nvr-bulk-bar");
  if (!bar) return;
  const count = nvrState.selected.size;
  bar.hidden = count === 0;
  if (count === 0) return;
  const label = bar.querySelector("#nvr-bulk-count");
  if (label) label.textContent = `Đã chọn ${count} camera`;
}

async function loadNvrs() {
  try {
    const [nvrs, cams, health] = await Promise.all([
      request("/api/nvrs"),
      request("/api/cameras").then((r) => r.items || []),
      // Sức khoẻ thật của từng camera; hỏng thì bảng vẫn dựng được, chỉ mất chip.
      request("/api/health").then((r) => r.recognition || {}).catch(() => ({})),
    ]);
    nvrState.nvrs = nvrs;
    nvrState.cameras = cams;
    nvrState.health = health;
    renderNvrStats();
    renderNvrList();
  } catch (err) {
    console.error("Không tải được danh sách NVR", err);
  }
}

/* Trước đây sửa camera dùng hai hộp prompt() liên tiếp: không thấy được giá trị
   cũ của trường thứ hai khi đang nhập trường thứ nhất, bấm Huỷ giữa chừng thì
   mất luôn nội dung vừa gõ, và không kiểm tra được bỏ trống. */
function openCameraEditForm(camera) {
  const modal = document.querySelector("#camera-edit-modal");
  const form = document.querySelector("#camera-edit-form");
  if (!modal || !form) return;
  document.querySelector("#camera-edit-title").textContent = `Sửa "${camera.name}"`;
  document.querySelector("#camera-edit-id").value = camera.id;
  form.name.value = camera.name;
  form.location.value = camera.location;
  form.coordinates.value = cameraWithPin(camera)
    ? `${camera.latitude}, ${camera.longitude}`
    : "";
  document.querySelector("#camera-edit-coord-error").hidden = true;
  modal.showModal();
}

const cameraEditForm = document.querySelector("#camera-edit-form");
if (cameraEditForm)
  cameraEditForm.addEventListener("submit", async (event) => {
    const id = document.querySelector("#camera-edit-id").value;
    const name = cameraEditForm.name.value.trim();
    const location = cameraEditForm.location.value.trim();
    const rawCoords = cameraEditForm.coordinates.value.trim();
    if (!id || !name || !location) return;

    const point = rawCoords ? parseCoordinates(rawCoords) : null;
    if (rawCoords && !point) {
      // Chặn ở đây, KHÔNG lưu: toạ độ sai làm ghim rơi giữa đại dương.
      event.preventDefault();
      const error = document.querySelector("#camera-edit-coord-error");
      error.hidden = false;
      return;
    }

    try {
      await request(`/api/cameras/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, location, ...(point || {}) }),
      });
      showToast("Đã cập nhật camera");
      await loadNvrs();
    } catch (err) {
      showToast("Lỗi: " + err.message, true);
    }
  });

async function runBulkAction(action) {
  const ids = Array.from(nvrState.selected);
  if (ids.length === 0) return;

  let location;
  if (action === "location") {
    location = prompt(`Đặt vị trí mới cho ${ids.length} camera:`, "");
    if (location === null || !location.trim()) return;
    location = location.trim();
  }
  if (action === "delete" && !confirm(`Xóa ${ids.length} camera đã chọn? Không hoàn tác được.`)) {
    return;
  }

  try {
    const res = await request("/api/cameras/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids, action, location }),
    });
    const verb = {
      enable: "bật AI cho",
      disable: "tắt AI cho",
      delete: "xóa",
      location: "đổi vị trí",
    }[action];
    const failed = res.failed.length;
    showToast(
      `Đã ${verb} ${res.affected} camera` + (failed ? `, ${failed} camera lỗi.` : "."),
      failed > 0,
    );
    nvrState.selected.clear();
    await loadNvrs();
  } catch (err) {
    showToast("Lỗi thao tác hàng loạt: " + err.message, true);
  }
}

const bulkBar = document.querySelector("#nvr-bulk-bar");
if (bulkBar)
  bulkBar.addEventListener("click", (event) => {
    const button = event.target.closest("[data-bulk]");
    if (!button) return;
    if (button.dataset.bulk === "clear") {
      nvrState.selected.clear();
      renderNvrList();
      return;
    }
    runBulkAction(button.dataset.bulk);
  });

/* Bản đồ dùng khung nhúng Google Maps KHÔNG cần khoá API:
   maps.google.com/maps?q=<lat>,<lng>&output=embed. Đổi lại, kiểu nhúng này chỉ
   ghim được MỘT điểm mỗi lần — muốn thấy tất cả camera trên cùng một bản đồ thì
   phải có khoá API hoặc một thư viện bản đồ khác. Vì vậy cột trái liệt kê toàn
   bộ camera có toạ độ để bấm chuyển qua lại. */
function cameraWithPin(camera) {
  return Number.isFinite(camera.latitude) && Number.isFinite(camera.longitude);
}

function openCameraMap(cameraId) {
  const modal = document.querySelector("#map-modal");
  if (!modal) return;
  nvrState.mapCameraId = cameraId;
  renderMap();
  if (!modal.open) modal.showModal();
}

function renderMap() {
  const pinned = nvrState.cameras.filter(cameraWithPin);
  const list = document.querySelector("#map-camera-list");
  const frame = document.querySelector("#map-frame");
  const empty = document.querySelector("#map-empty");
  const link = document.querySelector("#map-open-link");
  if (!list || !frame) return;

  const current =
    pinned.find((c) => c.id === nvrState.mapCameraId) || pinned[0] || null;
  nvrState.mapCameraId = current ? current.id : null;

  list.innerHTML = pinned.length
    ? pinned
        .map((c) => {
          const state = cameraStateOf(c.id);
          return `<button type="button" class="map-item ${c.id === nvrState.mapCameraId ? "active" : ""}" data-map-id="${c.id}">
            <span class="cam-state ${state.key}"><i></i></span>
            <span class="map-item-copy">
              <strong>${escapeHtml(c.name)}</strong>
              <small>${escapeHtml(c.location)}</small>
            </span>
          </button>`;
        })
        .join("")
    : "";

  const has = Boolean(current);
  empty.hidden = has;
  frame.hidden = !has;
  link.hidden = !has;
  document.querySelector("#map-count").textContent =
    `${pinned.length}/${nvrState.cameras.length} camera đã có toạ độ`;

  if (!has) {
    frame.removeAttribute("src");
    return;
  }
  const point = `${current.latitude},${current.longitude}`;
  const next = `https://maps.google.com/maps?q=${point}&z=17&hl=vi&output=embed`;
  // Gán lại src giống hệt sẽ nạp lại khung nhúng và nháy hình vô cớ.
  if (frame.getAttribute("src") !== next) frame.src = next;
  link.href = `https://www.google.com/maps/search/?api=1&query=${point}`;
  document.querySelector("#map-title").textContent = current.name;
  document.querySelector("#map-subtitle").textContent = `${current.location} • ${point}`;
}

const mapList = document.querySelector("#map-camera-list");
if (mapList)
  mapList.addEventListener("click", (event) => {
    const item = event.target.closest("[data-map-id]");
    if (!item) return;
    nvrState.mapCameraId = item.dataset.mapId;
    renderMap();
  });

const openMapBtn = document.querySelector("#open-map-btn");
if (openMapBtn)
  openMapBtn.addEventListener("click", () => openCameraMap(nvrState.mapCameraId));

/* ---------- Vẽ vùng nhận diện ----------
   Toạ độ lưu theo TỈ LỆ 0-1 của khung hình, không theo pixel: camera đổi độ
   phân giải hay đường ống đổi bề ngang chụp thì vùng vẫn đúng chỗ. */
const DEFAULT_ROI = [[0, 0.4], [1, 0.4], [1, 1], [0, 1]];
// mode: 'detect' = vùng NHẬN DIỆN (một đa giác), 'ignore' = vùng BỎ QUA
// (NHIỀU đa giác — chữ in chìm thường nằm rải ở vài góc: tên camera một chỗ,
// đồng hồ ngày giờ một chỗ khác).
const roiState = {
  cameraId: null,
  points: [],
  ratio: 9 / 16,
  mode: "detect",
  ignoreGroups: [],
};

function openRoiEditor(cameraId) {
  const camera = nvrState.cameras.find((c) => c.id === cameraId);
  const modal = document.querySelector("#roi-modal");
  if (!camera || !modal) return;

  roiState.cameraId = cameraId;
  roiState.points = (camera.roi_polygon || []).map((p) => [p[0], p[1]]);
  roiState.ignoreGroups = (camera.ignore_polygons || []).map((g) =>
    g.map((p) => [p[0], p[1]]),
  );
  roiState.mode = "detect";
  applyRoiMode();
  document.querySelector("#roi-title").textContent = `Vùng — ${camera.name}`;

  const image = document.querySelector("#roi-image");
  const loading = document.querySelector("#roi-loading");
  loading.hidden = false;
  loading.textContent = "Đang lấy ảnh từ camera…";
  image.removeAttribute("src");
  modal.showModal();

  // Ảnh nền là ảnh THẬT của camera, không phải khung trống: không nhìn thấy
  // đường thì không thể vẽ vùng cho đúng làn xe.
  fetch(`/api/cameras/${cameraId}/snapshot?width=960`)
    .then((response) => {
      if (!response.ok) throw new Error("chưa có hình");
      return response.blob();
    })
    .then((blob) => {
      image.src = URL.createObjectURL(blob);
      image.onload = () => {
        roiState.ratio = image.naturalHeight / Math.max(1, image.naturalWidth);
        loading.hidden = true;
        drawRoi();
      };
    })
    .catch(() => {
      loading.textContent =
        "Camera chưa có hình nên không xem trước được. Vẫn vẽ và lưu vùng được, nhưng nên đợi có hình cho chính xác.";
      drawRoi();
    });
}

function roiCanvasSize() {
  const canvas = document.querySelector("#roi-canvas");
  const rect = canvas.getBoundingClientRect();
  return { canvas, width: rect.width || 1, height: rect.height || 1 };
}

function applyRoiMode() {
  const laBoQua = roiState.mode === "ignore";
  document.querySelector("#roi-mode-detect").classList.toggle("is-active", !laBoQua);
  document.querySelector("#roi-mode-ignore").classList.toggle("is-active", laBoQua);
  document.querySelector("#roi-mode-detect").setAttribute("aria-pressed", String(!laBoQua));
  document.querySelector("#roi-mode-ignore").setAttribute("aria-pressed", String(laBoQua));
  document.querySelector("#roi-autodetect-btn").hidden = !laBoQua;
  document.querySelector("#roi-commit-btn").hidden = !laBoQua;
  // "Dùng mặc định" chỉ có nghĩa với vùng nhận diện; vùng bỏ qua không có mặc
  // định nào cả — không có chữ in chìm thì đúng là không cần vùng nào.
  document.querySelector("#roi-default-btn").hidden = laBoQua;
  drawRoi();
}

function drawRoiIgnore(ctx, width, height) {
  // Các vùng ĐÃ CHỐT: tô đỏ gạch chéo, khác hẳn vùng nhận diện màu lam, vì
  // hai thứ có ý nghĩa ngược nhau.
  roiState.ignoreGroups.forEach((group) => {
    const px = group.map(([x, y]) => [x * width, y * height]);
    ctx.beginPath();
    px.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    ctx.closePath();
    ctx.fillStyle = "rgba(251, 113, 133, 0.28)";
    ctx.fill();
    ctx.strokeStyle = "#fb7185";
    ctx.lineWidth = 2;
    ctx.setLineDash([5, 4]);
    ctx.stroke();
    ctx.setLineDash([]);
  });

  // Vùng ĐANG VẼ dở.
  const dangVe = roiState.points.map(([x, y]) => [x * width, y * height]);
  if (dangVe.length) {
    ctx.beginPath();
    dangVe.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
    if (dangVe.length >= 3) ctx.closePath();
    ctx.strokeStyle = "#f7b955";
    ctx.lineWidth = 2;
    ctx.stroke();
    ctx.fillStyle = "#f7b955";
    dangVe.forEach(([x, y], i) => {
      ctx.beginPath();
      ctx.arc(x, y, i === dangVe.length - 1 ? 7 : 5, 0, Math.PI * 2);
      ctx.fill();
    });
  }

  const note = document.querySelector("#roi-note");
  const soVung = roiState.ignoreGroups.length;
  if (roiState.points.length) {
    note.innerHTML = `Đang vẽ vùng mới: <strong>${roiState.points.length}</strong> đỉnh. Đủ 3 đỉnh thì bấm <strong>Xong vùng này</strong> để chốt.`;
  } else if (soVung) {
    note.innerHTML = `Có <strong>${soVung}</strong> vùng bỏ qua. Biển đọc được bên trong các vùng này sẽ bị vứt — dùng để loại chữ in chìm như tên camera và đồng hồ ngày giờ.`;
  } else {
    note.innerHTML =
      "Chưa có vùng bỏ qua nào. Bấm <strong>Tự dò chữ</strong> để máy tìm chữ in chìm trên video, hoặc bấm lên ảnh để tự khoanh.";
  }
  document.querySelector("#roi-save-btn").disabled =
    roiState.points.length > 0 && roiState.points.length < 3;
}

function drawRoi() {
  const { canvas, width, height } = roiCanvasSize();
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, width, height);

  if (roiState.mode === "ignore") {
    drawRoiIgnore(ctx, width, height);
    return;
  }

  const points = roiState.points.length ? roiState.points : DEFAULT_ROI;
  const dùngMặcĐịnh = roiState.points.length === 0;
  const pixels = points.map(([x, y]) => [x * width, y * height]);

  // Làm mờ phần NGOÀI vùng để thấy ngay chỗ nào bị bỏ qua.
  ctx.fillStyle = "rgba(4, 9, 15, 0.62)";
  ctx.fillRect(0, 0, width, height);
  ctx.globalCompositeOperation = "destination-out";
  ctx.beginPath();
  pixels.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.closePath();
  ctx.fill();
  ctx.globalCompositeOperation = "source-over";

  ctx.strokeStyle = dùngMặcĐịnh ? "#f7b955" : "#22d3ee";
  ctx.lineWidth = 2;
  ctx.setLineDash(dùngMặcĐịnh ? [7, 5] : []);
  ctx.beginPath();
  pixels.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
  ctx.closePath();
  ctx.stroke();
  ctx.setLineDash([]);

  if (!dùngMặcĐịnh) {
    ctx.fillStyle = "#22d3ee";
    pixels.forEach(([x, y], index) => {
      ctx.beginPath();
      ctx.arc(x, y, index === pixels.length - 1 ? 7 : 5, 0, Math.PI * 2);
      ctx.fill();
    });
  }

  const note = document.querySelector("#roi-note");
  if (dùngMặcĐịnh) {
    note.innerHTML =
      "Đang dùng <strong>vùng mặc định: 60% dưới khung hình</strong> — đo được biển chỉ đủ to để đọc từ khoảng 40% tính từ mép trên xuống. Bấm lên ảnh để vẽ vùng riêng.";
  } else if (roiState.points.length < 3) {
    note.innerHTML = `Đã đặt <strong>${roiState.points.length}</strong> đỉnh. Cần ít nhất <strong>3</strong> đỉnh mới lưu được.`;
  } else {
    note.innerHTML = `Vùng riêng <strong>${roiState.points.length}</strong> đỉnh. Chỉ xe có điểm chạm đường nằm trong vùng mới được đọc biển.`;
  }
  document.querySelector("#roi-save-btn").disabled =
    roiState.points.length > 0 && roiState.points.length < 3;
}

const roiCanvas = document.querySelector("#roi-canvas");
if (roiCanvas)
  roiCanvas.addEventListener("click", (event) => {
    const { width, height } = roiCanvasSize();
    const rect = roiCanvas.getBoundingClientRect();
    const x = (event.clientX - rect.left) / width;
    const y = (event.clientY - rect.top) / height;

    // Bấm lại đúng đỉnh cuối = xoá đỉnh đó, khỏi phải vẽ lại từ đầu khi lỡ tay.
    const last = roiState.points[roiState.points.length - 1];
    if (last && Math.hypot(last[0] - x, last[1] - y) < 0.02) {
      roiState.points.pop();
    } else {
      roiState.points.push([
        Math.min(1, Math.max(0, x)),
        Math.min(1, Math.max(0, y)),
      ]);
    }
    drawRoi();
  });

const roiClearBtn = document.querySelector("#roi-clear-btn");
if (roiClearBtn)
  roiClearBtn.addEventListener("click", () => {
    roiState.points = [];
    // Ở chế độ bỏ qua, "Vẽ lại" phải xoá cả các vùng đã chốt — nếu chỉ xoá
    // vùng đang vẽ dở thì bấm xong người dùng vẫn thấy y nguyên như cũ.
    if (roiState.mode === "ignore") roiState.ignoreGroups = [];
    drawRoi();
  });

const roiModeDetect = document.querySelector("#roi-mode-detect");
if (roiModeDetect)
  roiModeDetect.addEventListener("click", () => {
    if (roiState.mode === "detect") return;
    roiState.mode = "detect";
    const camera = nvrState.cameras.find((c) => c.id === roiState.cameraId);
    roiState.points = ((camera && camera.roi_polygon) || []).map((p) => [p[0], p[1]]);
    applyRoiMode();
  });

const roiModeIgnore = document.querySelector("#roi-mode-ignore");
if (roiModeIgnore)
  roiModeIgnore.addEventListener("click", () => {
    if (roiState.mode === "ignore") return;
    roiState.mode = "ignore";
    roiState.points = [];
    applyRoiMode();
  });

const roiCommitBtn = document.querySelector("#roi-commit-btn");
if (roiCommitBtn)
  roiCommitBtn.addEventListener("click", () => {
    if (roiState.points.length < 3) {
      showToast("Vùng cần ít nhất 3 đỉnh.", true);
      return;
    }
    roiState.ignoreGroups.push(roiState.points);
    roiState.points = [];
    drawRoi();
  });

const roiAutoBtn = document.querySelector("#roi-autodetect-btn");
if (roiAutoBtn)
  roiAutoBtn.addEventListener("click", async () => {
    roiAutoBtn.disabled = true;
    const cu = roiAutoBtn.textContent;
    // Mất ~6 giây: phải lấy nhiều khung CÁCH NHAU mới phân biệt được chữ in
    // chìm (đứng yên) với biển số (di chuyển).
    roiAutoBtn.textContent = "Đang dò…";
    try {
      const res = await request(
        `/api/cameras/${roiState.cameraId}/detect-text-regions`,
        { method: "POST" },
      );
      const vung = res.regions || [];
      if (!vung.length) {
        showToast("Không tìm thấy chữ in chìm nào trên video.");
      } else {
        roiState.ignoreGroups = vung;
        roiState.points = [];
        drawRoi();
        showToast(`Dò được ${vung.length} vùng chữ. Xem lại rồi bấm Lưu vùng.`);
      }
    } catch (err) {
      showToast("Không dò được: " + err.message, true);
    } finally {
      roiAutoBtn.disabled = false;
      roiAutoBtn.textContent = cu;
    }
  });

const roiDefaultBtn = document.querySelector("#roi-default-btn");
if (roiDefaultBtn)
  roiDefaultBtn.addEventListener("click", () => saveRoi([]));

const roiSaveBtn = document.querySelector("#roi-save-btn");
if (roiSaveBtn) roiSaveBtn.addEventListener("click", () => saveRoi(roiState.points));

async function saveRoi(points) {
  if (!roiState.cameraId) return;
  if (points.length > 0 && points.length < 3) return;

  if (roiState.mode === "ignore") {
    // Vùng đang vẽ dở mà đủ đỉnh thì chốt luôn, đừng bắt người dùng nhớ bấm
    // "Xong vùng này" rồi lặng lẽ nuốt mất công vẽ của họ.
    const groups = roiState.points.length >= 3
      ? [...roiState.ignoreGroups, roiState.points]
      : roiState.ignoreGroups;
    try {
      await request(`/api/cameras/${roiState.cameraId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ignore_polygons: groups }),
      });
      showToast(
        groups.length
          ? `Đã lưu ${groups.length} vùng bỏ qua, camera đang khởi động lại để áp dụng.`
          : "Đã xoá hết vùng bỏ qua.",
      );
      document.querySelector("#roi-modal").close();
      await loadNvrs();
    } catch (err) {
      showToast("Lỗi lưu vùng bỏ qua: " + err.message, true);
    }
    return;
  }

  try {
    await request(`/api/cameras/${roiState.cameraId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ roi_polygon: points }),
    });
    showToast(
      points.length
        ? `Đã lưu vùng ${points.length} đỉnh, camera đang khởi động lại để áp dụng.`
        : "Đã về vùng mặc định (60% dưới khung hình).",
    );
    document.querySelector("#roi-modal").close();
    await loadNvrs();
  } catch (err) {
    showToast("Lỗi lưu vùng: " + err.message, true);
  }
}

window.addEventListener("resize", () => {
  if (document.querySelector("#roi-modal")?.open) drawRoi();
});

/** Nhận "21.0278, 105.8342" hoặc link Google Maps dán vào. */
function parseCoordinates(text) {
  const value = String(text || "").trim();
  if (!value) return null;
  const match = value.match(/(-?\d{1,3}(?:\.\d+)?)\s*[,/]\s*(-?\d{1,3}(?:\.\d+)?)/)
    || value.match(/@(-?\d{1,3}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)/);
  if (!match) return null;
  const latitude = Number(match[1]);
  const longitude = Number(match[2]);
  if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return null;
  if (Math.abs(latitude) > 90 || Math.abs(longitude) > 180) return null;
  return { latitude, longitude };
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

const refreshNvrBtn = document.querySelector("#refresh-nvr-btn");
if (refreshNvrBtn)
  refreshNvrBtn.addEventListener("click", () => {
    clearThumbnails(); // làm mới phải lấy ảnh MỚI, không dùng lại ảnh đã nhớ
    loadNvrs();
  });

if (elements.addNvrBtn) elements.addNvrBtn.addEventListener("click", () => openNvrForm(null));

// Uỷ quyền sự kiện cho toàn bộ danh sách NVR
const nvrListEl = document.querySelector("#nvr-list");
if (nvrListEl)
  nvrListEl.addEventListener("click", async (e) => {
    const target = e.target.closest("[data-act]");
    if (!target) return;
    const { act, id } = target.dataset;

    if (act === "pick") {
      e.stopPropagation();
      nvrState.selected.has(id)
        ? nvrState.selected.delete(id)
        : nvrState.selected.add(id);
      renderNvrList();
      return;
    }

    if (act === "pick-all") {
      e.stopPropagation();
      const ids = (target.dataset.ids || "").split(",").filter(Boolean);
      const all = ids.every((one) => nvrState.selected.has(one));
      ids.forEach((one) =>
        all ? nvrState.selected.delete(one) : nvrState.selected.add(one),
      );
      renderNvrList();
      return;
    }

    if (act === "toggle") {
      nvrState.expanded.has(id) ? nvrState.expanded.delete(id) : nvrState.expanded.add(id);
      renderNvrList();
      return;
    }
    e.stopPropagation();

    if (act === "map-cam") {
      openCameraMap(id);
      return;
    }

    if (act === "roi-cam") {
      openRoiEditor(id);
      return;
    }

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
    } else if (act === "repair") {
      nvrState.busy.add(id);
      renderNvrList();
      try {
        const res = await request(`/api/nvrs/${id}/repair`, { method: "POST" });
        if (res.status === "blocked") {
          showToast(res.detail, true);
        } else {
          const r = res.report;
          const parts = [`đăng ký lại ${r.streams_reregistered} luồng`];
          if (r.workers_restarted) parts.push(`bật lại ${r.workers_restarted} camera`);
          if (r.orphans_removed) parts.push(`dọn ${r.orphans_removed} luồng thừa`);
          if (r.failures.length) parts.push(`${r.failures.length} camera vẫn lỗi`);
          showToast(`Đã sửa chữa: ${parts.join(", ")}.`, r.failures.length > 0);
        }
      } catch (err) {
        showToast("Lỗi sửa chữa: " + err.message, true);
      } finally {
        nvrState.busy.delete(id);
        clearThumbnails();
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
        await loadNvrs();
      } catch (err) {
        showToast("Lỗi: " + err.message, true);
      }
    } else if (act === "del-cam") {
      if (!confirm(`Xóa camera "${target.dataset.name}"?`)) return;
      try {
        await request(`/api/cameras/${id}`, { method: "DELETE" });
        showToast("Đã xóa camera");
        await loadNvrs();
      } catch (err) {
        showToast("Lỗi: " + err.message, true);
      }
    } else if (act === "edit-cam") {
      const cam = nvrState.cameras.find((c) => c.id === id);
      if (cam) openCameraEditForm(cam);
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
      await loadNvrs();
    } catch (err) {
      showToast("Lỗi thêm camera: " + err.message, true);
    } finally {
      importBtnEl.disabled = false;
      importBtnEl.textContent = "Thêm camera";
    }
  });

loadNvrs();
