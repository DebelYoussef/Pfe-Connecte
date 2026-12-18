import {
  Building2,
  Check,
  Eye,
  EyeOff,
  GraduationCap,
  LoaderCircle,
  MoveUpRight,
  School,
} from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import ThemeToggle from "./ThemeToggle";
import ErrorBanner from "./ErrorBanner";
import ConfirmCodeStep from "./auth/ConfirmCodeStep";
import RoleFields from "./auth/RoleFields";
import { api } from "../api";
import { saveSession, homeFor } from "../auth";
import useAuthConfig, { googleAvailable } from "../hooks/useAuthConfig";
import { startGoogleLogin as beginGoogleLogin } from "../lib/pkce";

const roles = [
  ["ETU", "Étudiant", GraduationCap],
  ["ENT", "Entreprise", Building2],
  ["ENS", "Enseignant", School],
];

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

export default function Signup() {
  const navigate = useNavigate();
  const { config, loading: configLoading } = useAuthConfig();
  const google = googleAvailable(config);
  const [step, setStep] = useState(1);
  const [role, setRole] = useState("ETU");
  const [form, setForm] = useState({
    firstName: "",
    lastName: "",
    email: "",
    password: "",
    confirmPassword: "",
    etab: "",
    department: "",
    specialty: "",
    gouvernorat: "",
    companyName: "",
    skills: [],
    expertise: [],
  });
  const [accepted, setAccepted] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState({});
  const [banner, setBanner] = useState(null);
  const [destination, setDestination] = useState("");

  const strength = useMemo(() => form.password
    ? Math.min(4,
      (form.password.length >= 8 ? 1 : 0) +
      (/[A-Z]/.test(form.password) ? 1 : 0) +
      (/\d/.test(form.password) ? 1 : 0) +
      (/[^A-Za-z0-9]/.test(form.password) ? 1 : 0))
    : 0, [form.password]);

  function setValue(key, value) {
    setForm((current) => key === "etab"
      ? { ...current, etab: value, department: "", specialty: "" }
      : key === "department"
        ? { ...current, department: value, specialty: "" }
        : { ...current, [key]: value });
    setErrors((current) => ({ ...current, [key]: "" }));
    setBanner(null);
  }

  function validate() {
    const next = {};
    if (!form.firstName) next.firstName = "Le prénom est obligatoire.";
    if (!form.lastName) next.lastName = "Le nom est obligatoire.";
    if (!form.email) next.email = "L’adresse e-mail est obligatoire.";
    else if (!/\S+@\S+\.\S+/.test(form.email)) next.email = "Saisissez une adresse e-mail valide.";
    if (form.password.length < 8) next.password = "Minimum 8 caractères.";
    if (form.confirmPassword !== form.password) next.confirmPassword = "Les mots de passe ne correspondent pas.";
    if (role === "ETU") {
      if (!form.etab) next.etab = "L’établissement est obligatoire.";
      if (!form.department) next.department = "Le département est obligatoire.";
      if (!form.specialty) next.specialty = "La spécialité est obligatoire.";
      if (!form.gouvernorat) next.gouvernorat = "Le gouvernorat est obligatoire.";
    }
    if (role === "ENT" && !form.companyName) next.companyName = "Le nom est obligatoire.";
    if (role === "ENS" && !form.etab) next.etab = "L’établissement est obligatoire.";
    if (!accepted) next.accepted = "Vous devez accepter les conditions.";
    return next;
  }

  function mapServerFields(details) {
    if (!details) return {};
    if (details.fields && typeof details.fields === "object" && !Array.isArray(details.fields)) return details.fields;
    if (Array.isArray(details.fields)) {
      return Object.fromEntries(details.fields.map((field) => [field, "Valeur invalide."]));
    }
    return {};
  }

  async function submit(event) {
    event.preventDefault();
    if (loading) return;
    setBanner(null);
    const nextErrors = validate();
    setErrors(nextErrors);
    const firstError = Object.keys(nextErrors)[0];
    if (firstError) {
      document.getElementById(firstError)?.focus();
      return;
    }
    const email = form.email.trim();
    const payload = role === "ETU"
      ? {
          role, email, password: form.password,
          firstName: form.firstName, lastName: form.lastName,
          etab: form.etab, department: form.department, specialty: form.specialty,
          gouvernorat: form.gouvernorat, skills: form.skills,
        }
      : role === "ENT"
        ? {
            role, email, password: form.password,
            firstName: form.firstName, lastName: form.lastName,
            companyName: form.companyName,
          }
        : {
            role, email, password: form.password,
            firstName: form.firstName, lastName: form.lastName,
            etab: form.etab, expertise: form.expertise,
          };
    setLoading(true);
    try {
      const result = await api("/v1/auth/signup", { method: "POST", body: payload });
      setForm((current) => ({ ...current, email: result.email || email }));
      setDestination(result.codeDelivery?.destination || email);
      setStep(2);
    } catch (signupError) {
      if (signupError.status === 409 && signupError.code === "EMAIL_TAKEN") {
        if (signupError.details?.provider === "GOOGLE") {
          setBanner({
            title: "Compte existant",
            message: "Un compte existe déjà avec cette adresse e-mail. Connectez-vous avec Google.",
            googleSignIn: true,
          });
        } else {
          setErrors((current) => ({ ...current, email: "Cette adresse e-mail est déjà utilisée." }));
          document.getElementById("email")?.focus();
        }
      } else if (signupError.status === 400) {
        setErrors((current) => ({ ...current, ...mapServerFields(signupError.details) }));
      } else if (signupError.status === 429) {
        setBanner({ title: "Trop de tentatives", message: "Trop de tentatives, réessayez dans un instant." });
      } else if (signupError.status === 502) {
        setBanner({ title: "Service indisponible", message: "Service d’authentification indisponible, réessayez plus tard." });
      } else {
        setBanner({ title: "Inscription impossible", message: signupError.message || "Réessayez dans un instant." });
      }
    } finally {
      setLoading(false);
    }
  }

  async function confirmedLogin() {
    try {
      const result = await api("/v1/auth/login", {
        method: "POST",
        body: { email: form.email.trim(), password: form.password },
      });
      saveSession({ token: result.token, user: result.user, loginMethod: "password" });
      setForm((current) => ({ ...current, password: "", confirmPassword: "" }));
      navigate(homeFor(result.user.role), { replace: true });
    } catch (loginError) {
      setForm((current) => ({ ...current, password: "", confirmPassword: "" }));
      navigate(`/login?confirmed=1&email=${encodeURIComponent(form.email.trim())}`, { replace: true });
    }
  }

  async function startGoogleLogin() {
    if (!google.ok || configLoading) return;
    try {
      await beginGoogleLogin(config);
    } catch (googleError) {
      setBanner({ title: "Connexion Google impossible", message: googleError.message });
    }
  }

  function field(key, label, type = "text") {
    return (
      <div className="field-group">
        <label htmlFor={key}>{label}</label>
        <input
          id={key}
          type={type}
          value={form[key]}
          onChange={(event) => setValue(key, event.target.value)}
          aria-invalid={errors[key] ? "true" : undefined}
        />
        {errors[key] && <p id={`${key}-error`} className="field-error">{errors[key]}</p>}
      </div>
    );
  }

  return (
    <main className="auth-page signup-page">
      <section className="brand-panel">
        <div className="panel-content">
          <Brand />
          <div className="welcome-copy">
            <p className="eyebrow">Construisez votre avenir</p>
            <h1>Rejoignez PFE Connect</h1>
            <p>Un seul espace pour votre stage de fin d’études.</p>
          </div>
          <div className="signup-steps">
            <div className="signup-step"><span>1</span><p>Postulez aux offres</p></div>
            <div className="signup-step"><span>2</span><p>Signez votre convention en ligne</p></div>
            <div className="signup-step"><span>3</span><p>Suivez votre stage et déposez votre rapport</p></div>
          </div>
          <p className="signup-prompt">
            Déjà un compte ? <Link to="/login">Se connecter</Link>
            <Link className="arrow-link" to="/login" aria-label="Se connecter">
              <MoveUpRight size={17} />
            </Link>
          </p>
        </div>
      </section>
      <section className="form-panel">
        <div className="form-topbar">
          <div className="compact-brand"><Brand /></div>
          <ThemeToggle />
        </div>
        <div className="signup-form-wrap">
          {step === 1 ? (
            <>
              <div className="form-heading">
                <p className="eyebrow">Créez votre espace</p>
                <h2>Créer un compte</h2>
                <p>Déjà inscrit ? <Link to="/login">Se connecter</Link></p>
              </div>
              {banner && (
                <>
                  <ErrorBanner title={banner.title} message={banner.message} onClose={() => setBanner(null)} />
                  {banner.googleSignIn && (
                    <button
                      className="google-button"
                      type="button"
                      disabled={!google.ok || configLoading}
                      title={!google.ok ? google.reason : undefined}
                      onClick={() => void startGoogleLogin()}
                    >
                      <GoogleIcon />Continuer avec Google
                    </button>
                  )}
                </>
              )}
              <form onSubmit={submit} noValidate>
                <fieldset className="role-selector">
                  <legend className="sr-only">Choisissez votre profil</legend>
                  {roles.map(([value, label, Icon]) => (
                    <button type="button" key={value} className={`role-card ${role === value ? "selected" : ""}`} onClick={() => { setRole(value); setErrors({}); setBanner(null); }} aria-pressed={role === value}>
                      <Icon size={18} /><span>{label}</span>{role === value && <Check className="role-check" size={14} />}
                    </button>
                  ))}
                </fieldset>
                <div className="name-grid">
                  {field("firstName", "Prénom")}
                  {field("lastName", "Nom")}
                </div>
                {field("email", "Adresse e-mail", "email")}
                <div className="field-group">
                  <label htmlFor="password">Mot de passe</label>
                  <div className="password-input-wrap">
                    <input id="password" type={showPassword ? "text" : "password"} value={form.password} onChange={(event) => setValue("password", event.target.value)} aria-invalid={errors.password ? "true" : undefined} />
                    <button type="button" className="password-toggle" onClick={() => setShowPassword((value) => !value)} aria-label={showPassword ? "Masquer le mot de passe" : "Afficher le mot de passe"}>
                      {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                    </button>
                  </div>
                  <div className="strength-bar">{[1, 2, 3, 4].map((value) => <span key={value} className={value <= strength ? `filled strength-${strength}` : ""} />)}</div>
                  {errors.password && <p id="password-error" className="field-error">{errors.password}</p>}
                </div>
                <div className="field-group">
                  <label htmlFor="confirmPassword">Confirmer le mot de passe</label>
                  <div className="password-input-wrap">
                    <input id="confirmPassword" type={showConfirm ? "text" : "password"} value={form.confirmPassword} onChange={(event) => setValue("confirmPassword", event.target.value)} aria-invalid={errors.confirmPassword ? "true" : undefined} />
                    <button type="button" className="password-toggle" onClick={() => setShowConfirm((value) => !value)} aria-label={showConfirm ? "Masquer le mot de passe" : "Afficher le mot de passe"}>
                      {showConfirm ? <EyeOff size={18} /> : <Eye size={18} />}
                    </button>
                  </div>
                  {errors.confirmPassword && <p id="confirmPassword-error" className="field-error">{errors.confirmPassword}</p>}
                </div>
                <RoleFields role={role} values={form} setValue={setValue} errors={errors} />
                <label className="terms-row">
                  <input id="accepted" type="checkbox" checked={accepted} onChange={(event) => setAccepted(event.target.checked)} />
                  <span>J’accepte les <Link to="/terms">conditions d’utilisation</Link></span>
                </label>
                {errors.accepted && <p id="accepted-error" className="field-error">{errors.accepted}</p>}
                <button className="submit-button" disabled={loading}>
                  {loading ? <><LoaderCircle className="spinner" size={18} /> Création en cours…</> : "Créer mon compte"}
                </button>
                <div className="social-divider"><span>ou</span></div>
                {!configLoading && (
                  <button className="google-button" type="button" disabled={!google.ok} title={!google.ok ? google.reason : undefined} onClick={() => void startGoogleLogin()}>
                    <GoogleIcon />Continuer avec Google
                  </button>
                )}
              </form>
            </>
          ) : (
            <>
              <div className="form-heading">
                <p className="eyebrow">Vérification</p>
                <h2>Confirmez votre adresse e-mail</h2>
              </div>
              <ConfirmCodeStep
                email={form.email}
                destination={destination}
                onConfirmed={confirmedLogin}
                onBack={() => setStep(1)}
              />
            </>
          )}
        </div>
      </section>
    </main>
  );
}
