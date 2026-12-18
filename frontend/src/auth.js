const TOKEN_KEY = "token";
const USER_KEY = "user";

const HOMES = {
  ETU: "/student",
  ENT: "/company",
  ENS: "/teacher",
  RESP: "/responsable",
  ADM: "/admin",
};

export function saveSession({ token, user }) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
  sessionStorage.removeItem("pendingGoogleProfile");
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("pfe:session-updated"));
  }
}

export function getToken() {
  return localStorage.getItem(TOKEN_KEY);
}

export function getUser() {
  try {
    return JSON.parse(localStorage.getItem(USER_KEY));
  } catch {
    return null;
  }
}

export function logout() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  sessionStorage.removeItem("pendingGoogleProfile");
  sessionStorage.removeItem("google_pkce_verifier");
  sessionStorage.removeItem("google_pkce_state");
  sessionStorage.removeItem("google_pkce_exchange");
}

export function homeFor(role) {
  return HOMES[role] ?? "/login";
}

function isExpired(token) {
  try {
    if (typeof token !== "string") return true;
    const parts = token.split(".");
    if (parts.length !== 3 || !parts[1]) return true;
    const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const payload = JSON.parse(atob(b64.padEnd(Math.ceil(b64.length / 4) * 4, "=")));
    return typeof payload.exp !== "number" || payload.exp * 1000 <= Date.now();
  } catch {
    return true;
  }
}

export function isAuthenticated() {
  const token = getToken();
  if (!token || !getUser()) return false;
  if (isExpired(token)) {
    logout();
    return false;
  }
  return true;
}