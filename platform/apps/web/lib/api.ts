import {readCookie} from "./utils";

let refreshPromise: Promise<boolean> | null = null;

async function refreshSession() {
  const csrf = decodeURIComponent(readCookie("camai_csrf"));
  const response = await fetch("/api/v1/auth/refresh", {
    method: "POST",
    credentials: "include",
    headers: {"X-CSRF-Token": csrf},
    cache: "no-store",
  });
  return response.ok;
}

export async function api<T>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("X-CSRF-Token", decodeURIComponent(readCookie("camai_csrf")));
  }
  const response = await fetch(path, {...init, method, headers, credentials: "include", cache: "no-store"});
  if (response.status === 401 && retry && !path.endsWith("/login")) {
    refreshPromise ??= refreshSession().finally(() => {refreshPromise = null;});
    if (await refreshPromise) return api<T>(path, init, false);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({detail: "Yêu cầu không thành công"}));
    const detail = body.detail;
    const message = Array.isArray(detail)
      ? detail.map((item) => typeof item?.msg === "string" ? item.msg : "Dữ liệu không hợp lệ").join("; ")
      : typeof detail === "string" ? detail : `HTTP ${response.status}`;
    throw new Error(message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}
