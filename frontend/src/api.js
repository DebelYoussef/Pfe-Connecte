import { clearSession, getToken } from "./auth";

const BASE_URL = (import.meta.env.VITE_API_URL || "").replace(/\/+$/, "");
const PUBLIC_PATHS = [
  "/v1/auth/login",
  "/v1/auth/signup",
  "/v1/auth/confirm",
  "/v1/auth/resend-code",
  "/v1/auth/config",
];

export async function api(
  path,
  { method = "GET", body, token: explicitToken, noRedirectOn401 = false, signal } = {},
) {
  const isPublic = PUBLIC_PATHS.includes(path.split("?")[0]);
  const token = explicitToken !== undefined ? explicitToken : getToken();

  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (token && !isPublic) headers.Authorization = `Bearer ${token}`;

  let res;
  try {
    res = await fetch(`${BASE_URL}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch {
    throw {
      status: 0,
      code: "NETWORK_ERROR",
      message: "Serveur injoignable",
      details: {},
    };
  }

  let data = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    if (res.status === 401 && !isPublic && !noRedirectOn401) {
      clearSession();
      window.location.assign("/login");
    }
    const e = data?.error ?? {};
    const error = {
      status: res.status,
      code: e.code ?? "HTTP_ERROR",
      message: e.message ?? (res.status === 401 ? "Unauthorized" : "Une erreur est survenue"),
      details: e.details ?? {},
    };
    if (
      res.status === 403 &&
      error.code === "PROFILE_REQUIRED" &&
      !isPublic &&
      !noRedirectOn401
    ) {
      clearSession();
      window.location.assign("/login?reason=profile");
    }
    throw error;
  }

  return data;
}
