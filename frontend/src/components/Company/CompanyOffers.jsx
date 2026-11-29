import {
  ArrowRight,
  BriefcaseBusiness,
  Eye,
  Pencil,
  Plus,
} from "lucide-react";
import { Link } from "react-router-dom";
import { useCompany } from "./companyContext";

const STATUS_LABELS = {
  OPEN: ["Ouverte", "company-status-open"],
  CLOSED: ["Clôturée", "company-status-closed"],
  FILLED: ["Pourvue", "company-status-filled"],
};

function SkeletonCards() {
  return (
    <div className="company-offer-list" aria-label="Chargement des offres">
      {[0, 1, 2].map((item) => (
        <div className="company-skeleton-row" key={item} />
      ))}
    </div>
  );
}

export default function CompanyOffers() {
  const {
    offers,
    offersLoading,
    offersError,
    counts,
    refreshOffers,
  } = useCompany();

  return (
    <div className="company-page">
      <div className="company-page-heading">
        <div>
          <p className="company-eyebrow">GESTION</p>
          <div className="company-page-title">Mes offres</div>
          <p className="company-muted">Gérez vos offres de stage et leur statut.</p>
        </div>
        <Link className="company-button" to="/company/offres/nouvelle">
          <Plus size={17} /> Créer une offre
        </Link>
      </div>

      <div className="company-stat-grid company-stat-grid-four">
        {[
          ["Total", offers.length],
          ["Ouvertes", counts.byStatus.OPEN],
          ["Pourvues", counts.byStatus.FILLED],
          ["Clôturées", counts.byStatus.CLOSED],
        ].map(([label, count]) => (
          <article className="company-stat-card company-stat-compact" key={label}>
            <span className="company-stat-label">{label}</span>
            <strong>{offersLoading || offersError ? "—" : count}</strong>
          </article>
        ))}
      </div>
      <section className="company-panel">
        {offersLoading ? (
          <SkeletonCards />
        ) : offersError ? (
          <div className="company-inline-error">
            <span>Impossible de charger vos offres.</span>
            <button type="button" className="company-text-link" onClick={() => refreshOffers().catch(() => {})}>
              Réessayer
            </button>
          </div>
        ) : offers.length ? (
          <div className="company-offer-list">
            {offers.map((offer) => {
              const status = STATUS_LABELS[offer.status] || [offer.status, ""];
              return (
                <article className="company-offer-row company-offer-row-card" key={offer.offerId}>
                  <span className="company-offer-row-icon"><BriefcaseBusiness size={18} /></span>
                  <span className="company-offer-row-copy">
                    <Link className="company-offer-title-link" to={`/company/offres/${offer.offerId}`}>
                      {offer.title}
                    </Link>
                    <small>{offer.gouvernorat} · {offer.durationWeeks} semaines</small>
                  </span>
                  <span className={`company-status ${status[1]}`}>{status[0]}</span>
                  <div className="company-row-actions">
                    <Link
                      className="company-icon-button"
                      to={`/company/offres/${offer.offerId}`}
                      title="Voir l’offre"
                      aria-label={`Voir l’offre ${offer.title}`}
                    >
                      <Eye size={17} />
                    </Link>
                    <Link
                      className="company-icon-button"
                      to={`/company/offres/${offer.offerId}/modifier`}
                      title="Modifier l’offre"
                      aria-label={`Modifier l’offre ${offer.title}`}
                    >
                      <Pencil size={17} />
                    </Link>
                    <Link
                      className="company-text-link company-applicants-link"
                      to={`/company/candidatures?offer=${encodeURIComponent(offer.offerId)}`}
                    >
                      Voir les candidatures <ArrowRight size={15} />
                    </Link>
                  </div>
                </article>
              );
            })}
          </div>
        ) : (
          <div className="company-empty-state">
            <BriefcaseBusiness size={24} />
            <strong>Vous n’avez pas encore d’offre</strong>
            <span>Créez votre première offre pour recevoir des candidatures.</span>
            <Link className="company-button company-button-secondary" to="/company/offres/nouvelle">
              <Plus size={16} /> Créer une offre
            </Link>
          </div>
        )}
      </section>
    </div>
  );
}
