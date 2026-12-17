import { Eye, EyeOff, LoaderCircle, MoveUpRight } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import ThemeToggle from "./ThemeToggle";
import ErrorBanner from "./ErrorBanner";
import ConfirmCodeStep from "./auth/ConfirmCodeStep";
import Tooltip from "./ui/Tooltip";
import { api } from "../api";
import { saveSession, homeFor } from "../auth";
import useAuthConfig, { googleAvailable } from "../hooks/useAuthConfig";
import { createCodeChallenge, createCodeVerifier, randomState } from "../lib/pkce";

function Brand() {
  return (
    <Link to="/login" className="brand-mark">
      <span className="brand-monogram">PC</span>
      <span>PFE Connect</span>
    </Link>
  );
}

const GoogleIcon = () => (
  <svg className="google-mark" viewBox="0 0 24 24" aria-hidden="true">
    <path fill="#4285F4" d="M21.35 12.23c0-.74-.07-1.45-.21-2.13H12v4.03h5.24a4.48 4.48 0 0 1-1.94 2.94v2.45h3.14c1.84-1.69 2.91-4.18 2.91-7.29Z" />
    <path fill="#34A853" d="M12 21.6c2.63 0 4.84-.87 6.45-2.36l-3.14-2.45c-.87.58-1.98.92-3.31.92-2.54 0-4.69-1.72-5.46-4.03H3.3v2.53A9.74 9.74 0 0 0 12 21.6Z" />
    <path fill="#FBBC05" d="M6.54 13.68A5.85 5.85 0 0 1 6.23 12c0-.58.11-1.15.31-1.68V7.79H3.3A9.74 9.74 0 0 0 2.27 12c0 1.52.36 2.96 1.03 4.21l3.24-2.53Z" />
    <path fill="#EA4335" d="M12 6.29c1.43 0 2.71.49 3.72 1.46l2.79-2.79C16.84 3.37 14.63 2.4 12 2.4a9.74 9.74 0 0 0-8.7 5.39l3.24 2.53c.77-2.31 2.92-4.03 5.46-4.03Z" />
  </svg>
);

export default function Login() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { config, loading: configLoading } = useAuthConfig();
  const google = googleAvailable(config);
  const [email, setEmail] = useState(searchParams.get("email") || "");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState({});
  const [banner, setBanner] = useState(() => {
    if (searchParams.get("reason") === "profile") {
      return { title: "Profil requis", message: "Votre profil n'est pas encore créé. Terminez votre inscription." };
    }
    if (searchParams.get("confirmed") === "1") {
      return { title: "Compte confirmé", message: "Compte confirmé. Connectez-vous." };
    }
    return null;
  });
  const [confirmation, setConfirmation] = useState(null);
  const [unconfirmedEmail, setUnconfirmedEmail] = useState("");

  async function submit(event) {
    event.preventDefault();
    if (loading) return;
    const nextErrors = {};
    if (!email) nextErrors.email = "L’adresse e-mail est obligatoire.";
    if (!password) nextErrors.password = "Le mot de passe est obligatoire.";
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length) return;
    setLoading(true);
    setBanner(null);
    try {
      const result = await api("/v1/auth/login", {
        method: "POST",
        body: { email: email.trim(), password },
      });
      saveSession({ token: result.token, user: result.user });
      setPassword("");
      navigate(homeFor(result.user.role), { replace: true });
    } catch (loginError) {
      if (loginError.status === 401) {
        setBanner({ title: "Connexion impossible", message: "Adresse e-mail ou mot de passe incorrect." });
      } else if (loginError.status === 403 && loginError.code === "EMAIL_NOT_CONFIRMED") {
        setUnconfirmedEmail(loginError.details?.email || email.trim());
        setBanner({ title: "Adresse non confirmée", message: "Votre adresse e-mail n'est pas confirmée." });
      } else if (loginError.status === 403 && loginError.code === "PROFILE_REQUIRED") {
        setBanner({ title: "Profil requis", message: "Votre compte n'a pas de profil. Recommencez l'inscription." });
      } else if (loginError.status === 429) {
        setBanner({ title: "Trop de tentatives", message: "Trop de tentatives. Réessayez dans quelques minutes." });
      } else if (loginError.status === 502) {
        setBanner({ title: "Service indisponible", message: "Service d'authentification indisponible, réessayez plus tard." });
      } else {
        setBanner({ title: "Connexion impossible", message: loginError.message || "Réessayez dans un instant." });
      }
    } finally {
      setLoading(false);
    }
  }

  async function confirmedLogin() {
    try {
      const result = await api("/v1/auth/login", {
        method: "POST",
        body: { email: confirmation.email, password: confirmation.password },
      });
      saveSession({ token: result.token, user: result.user });
      setPassword("");
      navigate(homeFor(result.user.role), { replace: true });
    } catch (loginError) {
      setPassword("");
      navigate(`/login?confirmed=1&email=${encodeURIComponent(confirmation.email)}`, { replace: true });
    }
  }

  async function startGoogleLogin() {
    if (!google.ok || configLoading) return;
    try {
      const verifier = createCodeVerifier();
      const challenge = await createCodeChallenge(verifier);
      const state = randomState();
      sessionStorage.setItem("google_pkce_verifier", verifier);
      sessionStorage.setItem("google_pkce_state", state);
      const redirectUri = `${window.location.origin}${config.callbackPath}`;
      const params = new URLSearchParams({
        client_id: config.clientId,
        response_type: "code",
        scope: "openid email profile",
        redirect_uri: redirectUri,
        identity_provider: "Google",
        code_challenge: challenge,
        code_challenge_method: "S256",
        state,
      });
      window.location.assign(`https://${config.hostedUiDomain}/oauth2/authorize?${params}`);
    } catch (googleError) {
      setBanner({ title: "Connexion Google impossible", message: googleError.message });
    }
  }

  return (
    <main className="auth-page">
      <section className="brand-panel login-brand">
        <div className="panel-content">
          <Brand />
          <div className="welcome-copy">
            <p className="eyebrow">Votre avenir professionnel commence ici</p>
            <h1>Bon retour parmi nous</h1>
            <p>Suivez votre stage de fin d’études, de la candidature au rapport final.</p>
          </div>
          <p className="signup-prompt">Pas encore de compte ? <Link to="/signup">Créer un compte</Link><Link className="arrow-link" to="/signup" aria-label="Créer un compte"><MoveUpRight size={17} /></Link></p>
        </div>
      </section>
      <section className="form-panel">
        <div className="form-topbar"><div className="compact-brand"><Brand /></div><ThemeToggle /></div>
        <div className="form-wrap">
          <div className="form-heading">
            <p className="eyebrow">Espace personnel</p>
            <h2>{confirmation ? "Confirmez votre adresse e-mail" : "Connexion"}</h2>
          </div>
          {banner && <ErrorBanner title={banner.title} message={banner.message} onClose={() => setBanner(null)} />}
          {unconfirmedEmail && !confirmation && (
            <button
              className="secondary-button"
              type="button"
              onClick={() => setConfirmation({ email: unconfirmedEmail, password })}
            >
              Saisir le code
            </button>
          )}
          {confirmation ? (
            <ConfirmCodeStep
              email={confirmation.email}
              password={confirmation.password}
              onConfirmed={confirmedLogin}
              onBack={() => setConfirmation(null)}
            />
          ) : (
            <form onSubmit={submit} noValidate>
              <div className="field-group">
                <label htmlFor="email">Adresse e-mail</label>
                <input id="email" type="email" value={email} onChange={(event) => { setEmail(event.target.value); setErrors((current) => ({ ...current, email: "" })); }} aria-invalid={errors.email ? "true" : undefined} />
                {errors.email && <p className="field-error">{errors.email}</p>}
              </div>
              <div className="field-group">
                <div className="password-label-row"><label htmlFor="password">Mot de passe</label></div>
                <div className="password-input-wrap">
                  <input id="password" type={show ? "text" : "password"} value={password} onChange={(event) => { setPassword(event.target.value); setErrors((current) => ({ ...current, password: "" })); }} aria-invalid={errors.password ? "true" : undefined} />
                  <button className="password-toggle" type="button" onClick={() => setShow((value) => !value)} aria-label={show ? "Masquer le mot de passe" : "Afficher le mot de passe"}>
                    {show ? <EyeOff size={18} /> : <Eye size={18} />}
                  </button>
                </div>
                {errors.password && <p className="field-error">{errors.password}</p>}
              </div>
              <button className="submit-button" disabled={loading}>
                {loading ? <><LoaderCircle className="spinner" size={18} /> Connexion en cours…</> : "Se connecter"}
              </button>
              <div className="social-divider"><span>ou</span></div>
              {!configLoading && (
                <Tooltip content={google.ok ? "Continuer avec Google" : google.reason}>
                  <button className="google-button" type="button" disabled={!google.ok} onClick={() => void startGoogleLogin()}>
                    <GoogleIcon />Continuer avec Google
                  </button>
                </Tooltip>
              )}
            </form>
          )}
        </div>
      </section>
    </main>
  );
}
