import { ArrowRight, BriefcaseBusiness, Plus } from "lucide-react";
import { Link } from "react-router-dom";
import { describeCompanyError, useCompany } from "./companyContext";

function SkeletonLines() {
  return (
    <div className="company-skeleton-list" aria-label="Chargement des offres">
      {[0, 1, 2].map((item) => (
        <div className="company-skeleton-row" key={item} />
      ))}
    </div>
  );
}

export default function CompanyHome() {
  const { offers, offersLoading, offersError, refreshOffers, counts } = useCompany();
  const openOffers = offers.filter((offer) => offer.status === "OPEN").slice(0, 4);

  return (
    <div className="company-page">
      <div className="company-page-heading company-home-heading">
        <div>
          <p className="company-eyebrow">TABLEAU DE BORD</p>
          <div className="company-page-title">Bonjour, bienvenue dans votre espace</div>
          <p className="company-muted">
            Retrouvez vos offres et suivez les candidatures reçues.
          </p>
        </div>
        <Link className="company-button" to="/company/offres/nouvelle">
          <Plus size={17} /> Publier une offre
        </Link>
      </div>

      <div className="company-stat-grid">
        <article className="company-stat-card">
          <span className="company-stat-icon"><BriefcaseBusiness size={19} /></span>
          <span className="company-stat-label">Offres ouvertes</span>
          <strong>{offersLoading || offersError ? "—" : counts.openOffers}</strong>
          <span className="company-muted">Offres actuellement publiées</span>
        </article>
        <Link className="company-stat-card company-stat-link" to="/company/candidatures">
          <span className="company-stat-label">Candidatures à traiter</span>
          <span className="company-stat-action">Voir les candidatures <ArrowRight size={16} /></span>
          <span className="company-muted">
            Le nombre apparaît lorsqu’il peut être calculé à partir des offres consultées.
          </span>
        </Link>
      </div>

      <section className="company-panel">
        <div className="company-section-heading">
          <div>
            <div className="company-section-title">Offres ouvertes</div>
            <p className="company-muted">Vos offres visibles par les étudiants.</p>
          </div>
          <Link className="company-text-link" to="/company/offres">
            Toutes les offres <ArrowRight size={15} />
          </Link>
        </div>
        {offersLoading ? (
          <SkeletonLines />
        ) : offersError ? (
          <div className="company-inline-error">
            <span>{describeCompanyError(offersError)}</span>
            <button type="button" className="company-text-link" onClick={() => refreshOffers().catch(() => {})}>
              Réessayer
            </button>
          </div>
        ) : openOffers.length ? (
          <div className="company-offer-list company-home-offer-list">
            {openOffers.map((offer) => (
              <Link
                className="company-offer-row"
                to={`/company/offres/${offer.offerId}`}
                key={offer.offerId}
              >
                <span className="company-offer-row-icon"><BriefcaseBusiness size={18} /></span>
                <span className="company-offer-row-copy">
                  <strong>{offer.title}</strong>
                  <small>{offer.gouvernorat} · {offer.durationWeeks} semaines</small>
                </span>
                <span className="company-status company-status-open">Ouverte</span>
                <ArrowRight className="company-row-arrow" size={17} />
              </Link>
            ))}
          </div>
        ) : (
          <div className="company-empty-state">
            <BriefcaseBusiness size={23} />
            <strong>Aucune offre ouverte pour le moment</strong>
            <span>Publiez une offre pour la rendre visible aux étudiants.</span>
            <Link className="company-button company-button-secondary" to="/company/offres/nouvelle">
              Créer une offre
            </Link>
          </div>
        )}
      </section>
    </div>
  );
}
