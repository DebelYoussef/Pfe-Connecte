import {
  ArrowLeft,
  Check,
  LoaderCircle,
  Pencil,
  RotateCcw,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useLocation, useParams } from "react-router-dom";
import ErrorBanner from "../ErrorBanner";
import { getOffer, updateOffer } from "../../services.company";
import { describeCompanyError, useCompany } from "./companyContext";

const OFFER_STATUS = {
  OPEN: ["Ouverte", "company-status-open"],
  CLOSED: ["Clôturée", "company-status-closed"],
  FILLED: ["Pourvue", "company-status-filled"],
};

export default function CompanyOfferDetail() {
  const { offerId } = useParams();
  const location = useLocation();
  const { refreshOffers } = useCompany();
  const [offer, setOffer] = useState(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [pendingStatus, setPendingStatus] = useState(null);
  const [updating, setUpdating] = useState(false);

  async function loadOffer() {
    setLoading(true);
    setLoadError(null);
    try {
      setOffer(await getOffer(offerId));
    } catch (error) {
      setLoadError(error);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    Promise.resolve().then(loadOffer);
    // Reload when navigating to a different offer.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offerId]);

  async function changeStatus() {
    if (!offer || !pendingStatus || updating) return;
    setUpdating(true);
    setActionError(null);
    try {
      const updated = await updateOffer(offerId, { status: pendingStatus });
      setOffer(updated);
      await refreshOffers();
      setPendingStatus(null);
    } catch (error) {
      setActionError(error);
      if (error.status === 409) {
        await refreshOffers().catch(() => {});
        await loadOffer();
      }
    } finally {
      setUpdating(false);
    }
  }

  const status = offer ? OFFER_STATUS[offer.status] : null;
  const similar = location.state?.similar ?? offer?.similar ?? [];
  const allowedTransitions = {
    OPEN: [
      ["CLOSED", "Clôturer l’offre", X, "secondary"],
      ["FILLED", "Marquer comme pourvue", Check, "primary"],
    ],
    CLOSED: [["OPEN", "Rouvrir l’offre", RotateCcw, "primary"]],
    FILLED: [],
  };

  if (loading) {
    return (
      <div className="company-panel company-detail-loading" aria-label="Chargement de l’offre">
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
        <button className="company-button" type="button" onClick={loadOffer}>Réessayer</button>
      </div>
    );
  }
  if (!offer) return null;

  return (
    <div className="company-page">
      <Link to="/company/offres" className="company-back-link">
        <ArrowLeft size={16} /> Retour à mes offres
      </Link>
      {actionError && (
        <div className="company-action-error">
          <ErrorBanner
            title={actionError.status === 409 ? "Changement de statut impossible" : "Action impossible"}
            message={describeCompanyError(actionError)}
            onClose={() => setActionError(null)}
          />
          <button type="button" className="company-button company-button-secondary" onClick={loadOffer}>
            Réessayer
          </button>
        </div>
      )}
      {similar.length > 0 && (
        <div className="company-similar-banner" role="status">
          <strong>Des sujets similaires ont été repérés.</strong>
          <span>Cette alerte ne bloque pas la publication.</span>
        </div>
      )}
      <section className="company-panel company-detail-panel">
        <div className="company-detail-topline">
          <span className={`company-status ${status?.[1]}`}>{status?.[0] || offer.status}</span>
          <span className="company-muted">Publiée le {offer.createdAt ? new Date(offer.createdAt).toLocaleDateString("fr-FR") : "—"}</span>
        </div>
        <div className="company-detail-heading">
          <div>
            <div className="company-page-title">{offer.title}</div>
            <p className="company-muted">{offer.companyName} · {offer.gouvernorat} · {offer.durationWeeks} semaines</p>
          </div>
          <Link to={`/company/offres/${offerId}/modifier`} className="company-button company-button-secondary">
            <Pencil size={16} /> Modifier
          </Link>
        </div>
        <div className="company-detail-actions">
          {allowedTransitions[offer.status].map(([next, label, Icon, style]) => (
            <button
              type="button"
              className={`company-button${style === "secondary" ? " company-button-secondary" : ""}`}
              key={next}
              onClick={() => setPendingStatus(next)}
            >
              <Icon size={16} /> {label}
            </button>
          ))}
          <Link className="company-button company-button-quiet" to={`/company/candidatures?offer=${encodeURIComponent(offerId)}`}>
            Voir les candidatures
          </Link>
        </div>
        <div className="company-detail-meta">
          <div><span>Mode de travail</span><strong>{offer.workMode || "Non précisé"}</strong></div>
          <div><span>Lieu</span><strong>{offer.gouvernorat || "—"}</strong></div>
          <div><span>Durée</span><strong>{offer.durationWeeks} semaines</strong></div>
        </div>
        <div className="company-detail-section">
          <div className="company-section-title">Description</div>
          <p className="company-description">{offer.description}</p>
        </div>
        {offer.skills?.length > 0 && (
          <div className="company-detail-section">
            <div className="company-section-title">Compétences recherchées</div>
            <div className="company-chip-list">{offer.skills.map((skill) => <span className="company-chip" key={skill}>{skill}</span>)}</div>
          </div>
        )}
        {offer.keywords?.length > 0 && (
          <div className="company-detail-section">
            <div className="company-section-title">Mots-clés</div>
            <div className="company-chip-list">{offer.keywords.map((keyword) => <span className="company-chip company-chip-muted" key={keyword}>{keyword}</span>)}</div>
          </div>
        )}
      </section>
      {pendingStatus && (
        <div className="company-dialog-backdrop" role="presentation">
          <section className="company-dialog" role="dialog" aria-modal="true" aria-labelledby="offer-status-title">
            <div id="offer-status-title" className="company-section-title">Confirmer le changement</div>
            <p>
              {pendingStatus === "FILLED"
                ? "Marquer cette offre comme pourvue ?"
                : pendingStatus === "CLOSED"
                  ? "Clôturer cette offre ?"
                  : "Rouvrir cette offre ?"}
            </p>
            <div className="company-dialog-actions">
              <button type="button" className="company-button company-button-secondary" onClick={() => setPendingStatus(null)} disabled={updating} title={updating ? "Mise à jour en cours" : undefined}>Annuler</button>
              <button type="button" className="company-button" onClick={changeStatus} disabled={updating} title={updating ? "Mise à jour en cours" : undefined}>
                {updating ? <LoaderCircle className="spinner" size={16} /> : null}
                {updating ? "Mise à jour…" : "Confirmer"}
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
