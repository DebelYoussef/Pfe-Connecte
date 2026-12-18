import { Check, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import ThemeToggle from "./ThemeToggle";
import ErrorBanner from "./ErrorBanner";
import RoleFields from "./auth/RoleFields";
import { api } from "../api";
import { saveSession, homeFor } from "../auth";

export default function CompleteProfile() {
  const navigate = useNavigate();
  const [pending, setPending] = useState(null);
  const [role, setRole] = useState("ETU");
  const [values, setValues] = useState({
    firstName: "",
    lastName: "",
    etab: "",
    department: "",
    specialty: "",
    gouvernorat: "",
    companyName: "",
    skills: [],
    expertise: [],
  });
  const [accepted, setAccepted] = useState(false);
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState({});
  const [banner, setBanner] = useState(null);
  const [checkingProfile, setCheckingProfile] = useState(true);

  useEffect(() => {
    let active = true;
    try {
      const parsed = JSON.parse(sessionStorage.getItem("pendingGoogleProfile"));
      if (!parsed?.idToken) {
        navigate("/login", { replace: true });
        return;
      }
      async function checkProfile() {
        try {
          const user = await api("/v1/me", {
            token: parsed.idToken,
            noRedirectOn401: true,
          });
          if (!active) return;
          saveSession({ token: parsed.idToken, user, loginMethod: "google" });
          navigate(homeFor(user.role), { replace: true });
        } catch (profileError) {
          if (!active) return;
          if (profileError.status === 403 && profileError.code === "PROFILE_REQUIRED") {
            setPending(parsed);
            setValues((current) => ({
              ...current,
              firstName: parsed.firstName || "",
              lastName: parsed.lastName || "",
            }));
          } else if (profileError.status === 401) {
            sessionStorage.removeItem("pendingGoogleProfile");
            navigate("/login", { replace: true });
          } else {
            setBanner({
              title: "Impossible de vérifier le profil",
              message: profileError.message || "Réessayez dans un instant.",
              retry: true,
            });
          }
        } finally {
          if (active) setCheckingProfile(false);
        }
      }
      void checkProfile();
    } catch {
      sessionStorage.removeItem("pendingGoogleProfile");
      navigate("/login", { replace: true });
    }
    return () => {
      active = false;
    };
  }, [navigate]);

  async function retryProfileCheck() {
    let parsed;
    try {
      parsed = JSON.parse(sessionStorage.getItem("pendingGoogleProfile"));
    } catch {
      parsed = null;
    }
    if (!parsed?.idToken) {
      navigate("/login", { replace: true });
      return;
    }
    setCheckingProfile(true);
    setBanner(null);
    try {
      const user = await api("/v1/me", {
        token: parsed.idToken,
        noRedirectOn401: true,
      });
      saveSession({ token: parsed.idToken, user, loginMethod: "google" });
      navigate(homeFor(user.role), { replace: true });
    } catch (profileError) {
      if (profileError.status === 403 && profileError.code === "PROFILE_REQUIRED") {
        setPending(parsed);
      } else if (profileError.status === 401) {
        sessionStorage.removeItem("pendingGoogleProfile");
        navigate("/login", { replace: true });
      } else {
        setBanner({
          title: "Impossible de vérifier le profil",
          message: profileError.message || "Réessayez dans un instant.",
          retry: true,
        });
      }
    } finally {
      setCheckingProfile(false);
    }
  }

  function setValue(key, value) {
    setValues((current) => key === "etab"
      ? { ...current, etab: value, department: "", specialty: "" }
      : key === "department"
        ? { ...current, department: value, specialty: "" }
        : { ...current, [key]: value });
    setErrors((current) => ({ ...current, [key]: "" }));
  }

  function validate() {
    const next = {};
    if (!values.firstName) next.firstName = "Le prénom est obligatoire.";
    if (!values.lastName) next.lastName = "Le nom est obligatoire.";
    if (role === "ETU") {
      if (!values.etab) next.etab = "L’établissement est obligatoire.";
      if (!values.department) next.department = "Le département est obligatoire.";
      if (!values.specialty) next.specialty = "La spécialité est obligatoire.";
      if (!values.gouvernorat) next.gouvernorat = "Le gouvernorat est obligatoire.";
    }
    if (role === "ENT" && !values.companyName) next.companyName = "Le nom est obligatoire.";
    if (role === "ENS" && !values.etab) next.etab = "L’établissement est obligatoire.";
    if (!accepted) next.accepted = "Vous devez accepter les conditions.";
    return next;
  }

  async function submit(event) {
    event.preventDefault();
    if (!pending || loading) return;
    const next = validate();
    setErrors(next);
    if (Object.keys(next).length) return;
    setLoading(true);
    setBanner(null);
    const payload = role === "ETU"
      ? {
          role, firstName: values.firstName, lastName: values.lastName,
          etab: values.etab, department: values.department,
          specialty: values.specialty, gouvernorat: values.gouvernorat,
          skills: values.skills,
        }
      : role === "ENT"
        ? { role, firstName: values.firstName, lastName: values.lastName, companyName: values.companyName }
        : { role, firstName: values.firstName, lastName: values.lastName, etab: values.etab, expertise: values.expertise };
    try {
      const result = await api("/v1/auth/complete-profile", {
        method: "POST",
        body: payload,
        token: pending.idToken,
        noRedirectOn401: true,
      });
      sessionStorage.removeItem("pendingGoogleProfile");
      saveSession({ token: pending.idToken, user: result.user, loginMethod: "google" });
      navigate(homeFor(result.user.role), { replace: true });
    } catch (profileError) {
      if (profileError.status === 409 && profileError.code === "PROFILE_EXISTS") {
        try {
          const user = await api("/v1/me", { token: pending.idToken, noRedirectOn401: true });
          sessionStorage.removeItem("pendingGoogleProfile");
          saveSession({ token: pending.idToken, user, loginMethod: "google" });
          navigate(homeFor(user.role), { replace: true });
        } catch {
          setBanner({ title: "Profil existant", message: "Impossible de charger votre profil. Recommencez la connexion." });
        }
      } else if (profileError.status === 409 && profileError.code === "EMAIL_TAKEN") {
        setBanner({ title: "Compte existant", code: "EMAIL_TAKEN", message: "Un compte existe déjà avec cette adresse e-mail. Connectez-vous avec votre mot de passe." });
      } else if (profileError.status === 401) {
        sessionStorage.removeItem("pendingGoogleProfile");
        setBanner({ title: "Session expirée", code: "SESSION_EXPIRED", message: "Votre session Google a expirée. Recommencez." });
      } else if (profileError.status === 403) {
        setBanner({
          title: "Création impossible",
          message: profileError.code === "EMAIL_NOT_VERIFIED"
            ? "Google n'a pas confirmé cette adresse e-mail. Utilisez un autre compte Google."
            : "Ce rôle ne peut pas être attribué automatiquement.",
        });
      } else if (profileError.status === 400) {
        const fields = profileError.details?.fields;
        if (fields && typeof fields === "object" && !Array.isArray(fields)) setErrors(fields);
        else setErrors((current) => ({ ...current, ...(Object.fromEntries((fields || []).map((key) => [key, "Valeur invalide."])))}));
      } else {
        setBanner({ title: "Création impossible", message: profileError.message || "Réessayez dans un instant." });
      }
    } finally {
      setLoading(false);
    }
  }

  function cancel() {
    sessionStorage.removeItem("pendingGoogleProfile");
    navigate("/login", { replace: true });
  }

  if (checkingProfile) return null;
  if (banner?.retry && !pending) {
    return (
      <main className="complete-profile-page">
        <section className="complete-profile-panel">
          <div className="complete-profile-topbar"><Link to="/login" className="brand-mark"><span className="brand-monogram">PC</span><span>PFE Connect</span></Link><ThemeToggle /></div>
          <div className="complete-profile-card">
            <ErrorBanner title={banner.title} message={banner.message} onRetry={retryProfileCheck} />
          </div>
        </section>
      </main>
    );
  }
  if (!pending) return null;
  return (
    <main className="complete-profile-page">
      <section className="complete-profile-panel">
        <div className="complete-profile-topbar"><Link to="/login" className="brand-mark"><span className="brand-monogram">PC</span><span>PFE Connect</span></Link><ThemeToggle /></div>
        <div className="complete-profile-card">
          <div className="complete-profile-intro">
            <span className="complete-profile-step">Étape finale</span>
            <h1>Complétez votre profil</h1>
          </div>
          {banner && <ErrorBanner title={banner.title} message={banner.message} onClose={() => setBanner(null)} />}
          {banner?.code === "EMAIL_TAKEN" && <Link className="text-button" to="/login">Se connecter avec votre mot de passe</Link>}
          {banner?.code === "SESSION_EXPIRED" && <Link className="text-button" to="/login">Recommencer la connexion</Link>}
          <form onSubmit={submit}>
            <div className="profile-google-note">
              <span className="profile-avatar">G</span>
              <div><strong>Compte Google connecté</strong><span>{pending.email}</span></div>
              <Check size={18} />
            </div>
            <div className="name-grid">
              <div className="field-group"><label htmlFor="profile-firstName">Prénom</label><input id="profile-firstName" value={values.firstName} onChange={(event) => setValue("firstName", event.target.value)} />{errors.firstName && <p className="field-error">{errors.firstName}</p>}</div>
              <div className="field-group"><label htmlFor="profile-lastName">Nom</label><input id="profile-lastName" value={values.lastName} onChange={(event) => setValue("lastName", event.target.value)} />{errors.lastName && <p className="field-error">{errors.lastName}</p>}</div>
            </div>
            <div className="field-group">
              <label>Votre profil</label>
              <div className="profile-role-options">
                {[["ETU", "Étudiant"], ["ENT", "Entreprise"], ["ENS", "Enseignant"]].map(([value, label]) => (
                  <button type="button" key={value} className={`profile-role-option${role === value ? " active" : ""}`} onClick={() => { setRole(value); setErrors({}); }} aria-pressed={role === value}>{label}</button>
                ))}
              </div>
            </div>
            <RoleFields role={role} values={values} setValue={setValue} errors={errors} idPrefix="profile" />
            <label className="terms-row"><input type="checkbox" checked={accepted} onChange={(event) => setAccepted(event.target.checked)} />J’accepte les <Link to="/terms">conditions d’utilisation</Link></label>
            {errors.accepted && <p className="field-error">{errors.accepted}</p>}
            <button className="submit-button" disabled={loading}>{loading ? <><LoaderCircle className="spinner" size={18} /> Enregistrement…</> : "Terminer mon profil"}</button>
            <button className="text-button" type="button" onClick={cancel}>Annuler</button>
          </form>
        </div>
      </section>
    </main>
  );
}
