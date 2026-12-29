const TOKEN_KEY = "token";
const USER_KEY = "user";

const HOMES = {
  ETU: "/student",
  ENT: "/company",
  ENS: "/teacher",
  RESP: "/responsable",
  ADM: "/admin",
};

export function saveSession({ token, user, loginMethod }) {
  localStorage.setItem(TOKEN_KEY, token);
  const persistedUser =
    user && typeof user === "object" ? { ...user } : user;
  if (persistedUser && typeof persistedUser === "object")
    delete persistedUser.cv;
  localStorage.setItem(USER_KEY, JSON.stringify(persistedUser));
  sessionStorage.removeItem("pendingGoogleProfile");
  if (loginMethod) localStorage.setItem("loginMethod", loginMethod);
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

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
  localStorage.removeItem("loginMethod");
  sessionStorage.removeItem("pendingGoogleProfile");
  sessionStorage.removeItem("google_pkce_verifier");
  sessionStorage.removeItem("google_pkce_state");
  sessionStorage.removeItem("google_pkce_exchange");
}

export async function logout() {
  let destination = "/login";
  if (localStorage.getItem("loginMethod") === "google") {
    try {
      const { getAuthConfigForLogout, googleAvailable } = await import("./hooks/useAuthConfig");
      const config = await getAuthConfigForLogout(2000);
      if (config?.hostedUiDomain && config.clientId && googleAvailable(config).ok) {
        const logoutUri = encodeURIComponent(`${window.location.origin}/login`);
        destination = `https://${config.hostedUiDomain}/logout?client_id=${encodeURIComponent(config.clientId)}&logout_uri=${logoutUri}`;
      }
    } catch {
      destination = "/login";
    }
  }
  clearSession();
  window.location.assign(destination);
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
    clearSession();
    return false;
  }
  return true;
}