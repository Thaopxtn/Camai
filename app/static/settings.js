// Trang cài đặt: mỗi tham số đi kèm số đo thật, và bảng tự kiểm tra bên phải
// để thấy ngay hậu quả của thay đổi vừa làm.
//
// Nguyên tắc: KHÔNG lưu tự động khi gõ. Vài tham số ở đây có thể làm sản lượng
// tụt 7 lần nếu đặt sai (đã có tiền lệ), nên phải là hành động cố ý.

const state = { items: [], nhom: [], choLuu: new Map() };

function toast(text, loi = false) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.classList.toggle("is-error", loi);
  el.hidden = false;
  clearTimeout(el._t);
  el._t = setTimeout(() => (el.hidden = true), 4200);
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

function dungInput(muc) {
  if (muc.kieu === "bool") {
    return `<label class="switch">
      <input type="checkbox" data-khoa="${muc.khoa}" ${muc.gia_tri ? "checked" : ""} />
      <span>${muc.gia_tri ? "Đang bật" : "Đang tắt"}</span>
    </label>`;
  }
  const buoc = muc.buoc ?? (muc.kieu === "int" ? 1 : 0.01);
  return `<div class="num-row">
    <input type="number" data-khoa="${muc.khoa}" value="${muc.gia_tri}"
      min="${muc.min ?? ""}" max="${muc.max ?? ""}" step="${buoc}" />
    ${muc.don_vi ? `<span class="unit">${muc.don_vi}</span>` : ""}
    <span class="range">${muc.min ?? ""}–${muc.max ?? ""}</span>
  </div>`;
}

function veMuc(muc) {
  return `<article class="tune ${muc.da_doi ? "is-changed" : ""}" data-khoa="${muc.khoa}">
    <div class="tune-head">
      <h3>${muc.ten}</h3>
      ${muc.da_doi ? '<span class="badge-changed">đã đổi</span>' : ""}
      ${muc.can_khoi_dong_lai ? '<span class="badge-restart">cần khởi động lại</span>' : ""}
    </div>
    <p class="tune-what">${muc.giai_thich}</p>
    ${dungInput(muc)}
    ${muc.huong_dan ? `<p class="tune-guide"><strong>Số đo:</strong> ${muc.huong_dan}</p>` : ""}
    ${muc.canh_bao ? `<p class="tune-warn"><strong>Cảnh báo:</strong> ${muc.canh_bao}</p>` : ""}
    <div class="tune-actions">
      <button type="button" class="mini" data-act="luu" data-khoa="${muc.khoa}">Áp dụng</button>
      ${muc.da_doi ? `<button type="button" class="mini ghost" data-act="reset" data-khoa="${muc.khoa}">Về mặc định</button>` : ""}
    </div>
  </article>`;
}

function ve() {
  const goc = document.getElementById("danh-sach");
  goc.innerHTML = state.nhom
    .map((ten) => {
      const cua = state.items.filter((m) => m.nhom === ten);
      if (!cua.length) return "";
      return `<section class="group">
        <h2>${ten}</h2>
        ${cua.map(veMuc).join("")}
      </section>`;
    })
    .join("");
}

async function tai() {
  try {
    const d = await api("/api/settings");
    state.items = d.items;
    state.nhom = d.nhom;
    ve();
  } catch (err) {
    document.getElementById("danh-sach").innerHTML =
      `<p class="loading">Không tải được cài đặt: ${err.message}</p>`;
  }
}

document.getElementById("danh-sach").addEventListener("click", async (ev) => {
  const nut = ev.target.closest("button[data-act]");
  if (!nut) return;
  const khoa = nut.dataset.khoa;

  if (nut.dataset.act === "reset") {
    try {
      await api(`/api/settings/${khoa}`, { method: "DELETE" });
      toast("Đã xoá tuỳ chỉnh. Khởi động lại phần mềm để về mặc định.");
      await tai();
    } catch (err) {
      toast("Lỗi: " + err.message, true);
    }
    return;
  }

  const o = document.querySelector(`[data-khoa="${khoa}"] input`);
  const gia_tri = o.type === "checkbox" ? o.checked : Number(o.value);
  try {
    const d = await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ thay_doi: { [khoa]: gia_tri } }),
    });
    toast(
      d.can_khoi_dong_lai
        ? "Đã lưu. Tham số này chỉ có hiệu lực sau khi khởi động lại phần mềm."
        : "Đã áp dụng ngay. Xem bảng tự kiểm tra bên phải sau vài phút.",
    );
    await tai();
  } catch (err) {
    toast("Lỗi: " + err.message, true);
  }
});

// --------------------------------------------------------------- Tự kiểm tra
async function capNhatKiemTra() {
  try {
    const d = await api("/api/selftest");
    document.getElementById("kpi-phut").textContent = d.san_luong.phut_qua;
    document.getElementById("kpi-5phut").textContent = d.san_luong.trung_binh_5_phut;
    document.getElementById("kpi-queue").textContent = d.tong.hang_doi;
    document.getElementById("kpi-xe").textContent = d.tong.xe;

    document.getElementById("bang-camera").innerHTML = d.camera
      .map(
        (c) => `<tr class="${c.loi || !c.luong ? "is-bad" : ""}">
          <td>${c.camera}</td>
          <td class="${c.hang_doi > 40 ? "warn" : ""}">${c.hang_doi}</td>
          <td>${c.xe}</td>
          <td class="${c.ocr_ms > 800 ? "warn" : ""}">${c.ocr_ms}ms</td>
          <td>${c.luot_moi_phut}</td>
        </tr>`,
      )
      .join("");

    document.getElementById("chan-trang").textContent =
      `${d.tong.camera_co_luong}/${d.tong.tong_camera} camera có luồng · ` +
      `${d.tong.luot_moi_phut} lượt đọc/phút · rơi ${d.tong.roi_khung}/giây`;
  } catch {
    document.getElementById("chan-trang").textContent = "Không lấy được thông số.";
  }
}

tai();
capNhatKiemTra();
setInterval(capNhatKiemTra, 10000);
