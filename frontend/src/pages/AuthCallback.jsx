import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import ThemeToggle from "../components/ThemeToggle";
import { api } from "../api";
import { saveSession, homeFor } from "../auth";
import useAuthConfig from "../hooks/useAuthConfig";

export default function AuthCallback() {
  const navigate = useNavigate();
  const { config, loading } = useAuthConfig();
  const [message, setMessage] = useState("Connexion en cours…");
  const running = useRef(false);

  useEffect(() => {
    if (loading || running.current) return;
    const params = new URLSearchParams(window.location.search);
    const code = params.get("code");
    const state = params.get("state");
    const oauthError = params.get("error");
    if (oauthError) {
      setMessage("Connexion Google annulée.");
      return;
    }
    if (!code) {
      setMessage("Connexion Google annulée.");
      return;
    }
    if (!config?.hostedUiDomain) {
      setMessage("Connexion Google indisponible.");
      return;
    }
    const savedState = sessionStorage.getItem("google_pkce_state");
    if (!savedState || state !== savedState) {
      setMessage("Session de connexion invalide, réessayez.");
      return;
    }
    running.current = true;
    if (sessionStorage.getItem("google_pkce_exchange") === "used") {
      setMessage("Session de connexion déjà utilisée.");
      return;
    }
    sessionStorage.setItem("google_pkce_exchange", "used");

    async function exchange() {
      const verifier = sessionStorage.getItem("google_pkce_verifier");
      if (!verifier) {
        setMessage("Session de connexion invalide, réessayez.");
        return;
      }
      const redirectUri = `${window.location.origin}${config.callbackPath}`;
      try {
        const response = await fetch(`https://${config.hostedUiDomain}/oauth2/token`, {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: new URLSearchParams({
            grant_type: "authorization_code",
            client_id: config.clientId,
            code,
            redirect_uri: redirectUri,
            code_verifier: verifier,
          }),
        });
        const data = await response.json();
        if (!response.ok || !data.id_token) {
          setMessage("Connexion Google impossible. Réessayez.");
          return;
        }
        const idToken = data.id_token;
        try {
          const user = await api("/v1/me", {
            token: idToken,
            noRedirectOn401: true,
          });
          if (import.meta.env.DEV) {
            console.debug("[auth callback] GET /v1/me", { status: 200, code: null });
          }
          saveSession({ token: idToken, user, loginMethod: "google" });
          navigate(homeFor(user.role), { replace: true });
        } catch (meError) {
          if (import.meta.env.DEV) {
            console.debug("[auth callback] GET /v1/me", {
              status: meError.status,
              code: meError.code,
            });
          }
          if (meError.status === 403 && meError.code === "PROFILE_REQUIRED") {
            sessionStorage.setItem("pendingGoogleProfile", JSON.stringify({
              idToken,
              email: meError.details?.email || "",
              firstName: meError.details?.firstName || "",
              lastName: meError.details?.lastName || "",
            }));
            navigate("/signup/complete-profile", { replace: true });
          } else {
            setMessage(meError.status === 401
              ? "Votre session Google a expiré. Recommencez."
              : "Connexion Google impossible. Réessayez.");
          }
        }
      } catch {
        setMessage("Connexion Google impossible. Réessayez.");
      } finally {
        sessionStorage.removeItem("google_pkce_verifier");
        sessionStorage.removeItem("google_pkce_state");
      }
    }
    void exchange();
  }, [config, loading, navigate]);

  return (
    <main className="complete-profile-page">
      <section className="complete-profile-panel">
        <div className="complete-profile-topbar"><span>PFE Connect</span><ThemeToggle /></div>
        <div className="complete-profile-card">
          <div className="complete-profile-intro">
            <h1>{loading ? "Connexion en cours…" : message}</h1>
          </div>
          {!loading && message !== "Connexion en cours…" && (
            <Link className="submit-button" to="/login">Retour à la connexion</Link>
          )}
        </div>
      </section>
    </main>
  );
}
