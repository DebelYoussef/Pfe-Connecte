import { ArrowLeft, LoaderCircle, Save } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import ErrorBanner from "../ErrorBanner";
import { createOffer, getOffer, updateOffer } from "../../services.company";
import { describeCompanyError, useCompany } from "./companyContext";

const EMPTY_FORM = {
  title: "",
  description: "",
  keywords: "",
  skills: "",
  gouvernorat: "",
  durationWeeks: "12",
  workMode: "",
};

function splitList(value) {
  return value.split(/[,\n;]/).map((part) => part.trim()).filter(Boolean);
}

function getFieldErrors(error) {
  const details = error?.details || {};
  const result = {};
  if (typeof details.field === "string") result[details.field] = error.message;
  if (Array.isArray(details.missing)) {
    details.missing.forEach((field) => {
      result[field] = `${field} est obligatoire.`;
    });
  }
  return result;
}

function getBannerMessage(error, fieldErrors) {
  const details = error?.details || {};
  const extras = [];
  if (Array.isArray(details.unknown) && details.unknown.length) {
    extras.push(`Champs non reconnus : ${details.unknown.join(", ")}.`);
  }
  if (Object.keys(fieldErrors).length) {
    extras.push(Object.values(fieldErrors).join(" "));
  }
  return extras.join(" ") || describeCompanyError(error);
}

export default function CompanyOfferForm() {
  const { offerId } = useParams();
  const editing = Boolean(offerId);
  const navigate = useNavigate();
  const { refreshOffers } = useCompany();
  const [values, setValues] = useState(EMPTY_FORM);
  const [loading, setLoading] = useState(editing);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const [error, setError] = useState(null);
  const [fieldErrors, setFieldErrors] = useState({});
  const [similar, setSimilar] = useState([]);
  const title = useMemo(
    () => (editing ? "Modifier l’offre" : "Créer une offre"),
    [editing],
  );

  async function loadOffer() {
    if (!editing) return;
    setLoading(true);
    setLoadError(null);
    try {
      const offer = await getOffer(offerId);
      setValues({
        title: offer.title || "",
        description: offer.description || "",
        keywords: (offer.keywords || []).join(", "),
        skills: (offer.skills || []).join(", "),
        gouvernorat: offer.gouvernorat || "",
        durationWeeks: String(offer.durationWeeks || ""),
        workMode: offer.workMode || "",
      });
    } catch (loadFailure) {
      setLoadError(loadFailure);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    Promise.resolve().then(loadOffer);
    // Load only when the target offer changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offerId]);

  function updateField(key, value) {
    setValues((current) => ({ ...current, [key]: value }));
    setFieldErrors((current) => ({ ...current, [key]: "" }));
    setError(null);
  }

  async function submit(event) {
    event.preventDefault();
    if (saving) return;
    setError(null);
    setFieldErrors({});
    const payload = {
      title: values.title.trim(),
      description: values.description.trim(),
      keywords: splitList(values.keywords),
      skills: splitList(values.skills),
      gouvernorat: values.gouvernorat.trim(),
      durationWeeks: Number(values.durationWeeks),
      workMode: values.workMode,
    };
    const localErrors = {};
    if (!payload.title || payload.title.length > 200) {
      localErrors.title = "Saisissez un titre de 1 à 200 caractères.";
    }
    if (!payload.description || payload.description.length > 5000) {
      localErrors.description = "Saisissez une description de 1 à 5 000 caractères.";
    }
    if (!payload.gouvernorat || payload.gouvernorat.length > 100 || payload.gouvernorat.includes("#")) {
      localErrors.gouvernorat = "Saisissez une région valide, sans le caractère #.";
    }
    if (!Number.isInteger(payload.durationWeeks) || payload.durationWeeks < 1) {
      localErrors.durationWeeks = "La durée doit être un nombre entier supérieur ou égal à 1.";
    }
    if (payload.skills.length > 30 || payload.skills.some((item) => !item)) {
      localErrors.skills = "Ajoutez au maximum 30 compétences non vides.";
    }
    if (payload.keywords.length > 30 || payload.keywords.some((item) => !item)) {
      localErrors.keywords = "Ajoutez au maximum 30 mots-clés non vides.";
    }
    if (Object.keys(localErrors).length) {
      setFieldErrors(localErrors);
      return;
    }
    setSaving(true);
    try {
      const saved = editing
        ? await updateOffer(offerId, payload)
        : await createOffer(payload);
      setSimilar(saved.similar || []);
      await refreshOffers().catch(() => {});
      navigate(`/company/offres/${saved.offerId}`, {
        state: { similar: saved.similar || [] },
      });
    } catch (saveError) {
      setFieldErrors(getFieldErrors(saveError));
      setError(saveError);
    } finally {
      setSaving(false);
    }
  }

  if (loading) {
    return (
      <div className="company-panel company-form-loading" aria-label="Chargement de l’offre">
        <div className="company-skeleton-row" />
        <div className="company-skeleton-row" />
        <div className="company-skeleton-row" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="company-state-panel">
        <strong>{loadError.status === 404 ? "Offre introuvable" : "Impossible de charger l’offre"}</strong>
        <p>{describeCompanyError(loadError)}</p>
        <button type="button" className="company-button" onClick={loadOffer}>Réessayer</button>
      </div>
    );
  }

  return (
    <div className="company-page company-form-page">
      <Link to={editing ? `/company/offres/${offerId}` : "/company/offres"} className="company-back-link">
        <ArrowLeft size={16} /> {editing ? "Retour à l’offre" : "Retour aux offres"}
      </Link>
      <div className="company-page-heading">
        <div>
          <p className="company-eyebrow">OFFRES</p>
          <div className="company-page-title">{title}</div>
          <p className="company-muted">Les champs marqués d’un astérisque sont obligatoires.</p>
        </div>
      </div>
      <form className="company-panel company-offer-form" onSubmit={submit} noValidate>
        {error && (
          <div>
            <ErrorBanner
              title={error.status === 400 ? "Informations à corriger" : "Enregistrement impossible"}
              message={getBannerMessage(error, fieldErrors)}
              onClose={() => setError(null)}
            />
            <button type="button" className="company-button company-button-secondary company-retry-button" onClick={submit}>
              Réessayer
            </button>
          </div>
        )}
        {similar.length > 0 && (
          <div className="company-similar-banner" role="status">
            <strong>Des sujets similaires ont été repérés.</strong>
            <span>Vous pouvez tout de même publier cette offre.</span>
          </div>
        )}
        <div className="company-field">
          <label htmlFor="offer-title">Titre de l’offre <span>*</span></label>
          <input
            id="offer-title"
            value={values.title}
            maxLength={200}
            aria-invalid={Boolean(fieldErrors.title)}
            onChange={(event) => updateField("title", event.target.value)}
          />
          {fieldErrors.title && <p className="company-field-error">{fieldErrors.title}</p>}
        </div>
        <div className="company-field">
          <label htmlFor="offer-description">Description <span>*</span></label>
          <textarea
            id="offer-description"
            value={values.description}
            maxLength={5000}
            rows={7}
            aria-invalid={Boolean(fieldErrors.description)}
            onChange={(event) => updateField("description", event.target.value)}
          />
          {fieldErrors.description && <p className="company-field-error">{fieldErrors.description}</p>}
        </div>
        <div className="company-field-grid">
          <div className="company-field">
            <label htmlFor="offer-location">Gouvernorat <span>*</span></label>
            <input
              id="offer-location"
              value={values.gouvernorat}
              maxLength={100}
              aria-invalid={Boolean(fieldErrors.gouvernorat)}
              onChange={(event) => updateField("gouvernorat", event.target.value)}
            />
            {fieldErrors.gouvernorat && <p className="company-field-error">{fieldErrors.gouvernorat}</p>}
          </div>
          <div className="company-field">
            <label htmlFor="offer-duration">Durée (semaines) <span>*</span></label>
            <input
              id="offer-duration"
              type="number"
              min="1"
              step="1"
              value={values.durationWeeks}
              aria-invalid={Boolean(fieldErrors.durationWeeks)}
              onChange={(event) => updateField("durationWeeks", event.target.value)}
            />
            {fieldErrors.durationWeeks && <p className="company-field-error">{fieldErrors.durationWeeks}</p>}
          </div>
        </div>
        <div className="company-field-grid">
          <div className="company-field">
            <label htmlFor="offer-skills">Compétences</label>
            <input
              id="offer-skills"
              value={values.skills}
              aria-invalid={Boolean(fieldErrors.skills)}
              placeholder="Ex. React, conception, analyse"
              onChange={(event) => updateField("skills", event.target.value)}
            />
            <small>Séparez les compétences par une virgule.</small>
            {fieldErrors.skills && <p className="company-field-error">{fieldErrors.skills}</p>}
          </div>
          <div className="company-field">
            <label htmlFor="offer-keywords">Mots-clés</label>
            <input
              id="offer-keywords"
              value={values.keywords}
              aria-invalid={Boolean(fieldErrors.keywords)}
              placeholder="Ex. développement, web"
              onChange={(event) => updateField("keywords", event.target.value)}
            />
            <small>Séparez les mots-clés par une virgule.</small>
            {fieldErrors.keywords && <p className="company-field-error">{fieldErrors.keywords}</p>}
          </div>
        </div>
        <div className="company-field company-work-mode">
          <label htmlFor="offer-work-mode">Mode de travail</label>
          <select
            id="offer-work-mode"
            value={values.workMode}
            onChange={(event) => updateField("workMode", event.target.value)}
          >
            <option value="">À préciser</option>
            <option value="Sur site">Sur site</option>
            <option value="Hybride">Hybride</option>
            <option value="À distance">À distance</option>
          </select>
          <small>Enregistré uniquement sur cet appareil pour le moment</small>
        </div>
        <div className="company-form-footer">
          <Link className="company-button company-button-secondary" to={editing ? `/company/offres/${offerId}` : "/company/offres"}>
            Annuler
          </Link>
          <button type="submit" className="company-button" disabled={saving} title={saving ? "Enregistrement en cours" : undefined}>
            {saving ? <LoaderCircle className="spinner" size={17} /> : <Save size={17} />}
            {saving ? "Enregistrement…" : editing ? "Enregistrer les modifications" : "Publier l’offre"}
          </button>
        </div>
      </form>
    </div>
  );
}
