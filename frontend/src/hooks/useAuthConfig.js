import { useEffect, useState } from "react";
import { api } from "../api";

let cache = null;
let loadPromise = null;

export async function getAuthConfigForLogout(timeoutMs = 2000) {
  if (cache) return cache;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    cache = await api("/v1/auth/config", { signal: controller.signal });
    return cache;
  } finally {
    window.clearTimeout(timer);
  }
}

export function googleAvailable(config) {
  if (!config?.googleEnabled || !config.hostedUiDomain) {
    return {
      ok: false,
      reason: "Connexion Google indisponible depuis cette adresse. Utilisez http://localhost:5173 ou une adresse https.",
    };
  }
  if (window.location.hostname !== "localhost" && window.location.protocol !== "https:") {
    return {
      ok: false,
      reason: "Connexion Google indisponible depuis cette adresse. Utilisez http://localhost:5173 ou une adresse https.",
    };
  }
  return { ok: true, reason: "" };
}

export default function useAuthConfig() {
  const [config, setConfig] = useState(cache);
  const [loading, setLoading] = useState(!cache);
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    async function load() {
      if (!cache) {
        try {
          loadPromise ||= api("/v1/auth/config");
          cache = await loadPromise;
        } catch (loadError) {
          loadPromise = null;
          if (active) setError(loadError);
        } finally {
          if (active) setLoading(false);
        }
      }
      if (active) setConfig(cache);
      if (active) setLoading(false);
    }
    void load();
    return () => {
      active = false;
    };
  }, []);

  return { config, loading, error };
}
