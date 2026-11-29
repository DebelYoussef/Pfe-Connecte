import {
  Check,
  Clock3,
  FileText,
  LoaderCircle,
  RefreshCw,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import ErrorBanner from "../ErrorBanner";
import { describeCompanyError, useCompany } from "./companyContext";

const APPLICATION_LABELS = {
  PENDING: ["En attente", "company-status-pending"],
  VIEWED: ["Vue", "company-status-viewed"],
  IN_PROGRESS: ["En cours", "company-status-progress"],
  ACCEPTED: ["Acceptée", "company-status-accepted"],
  REJECTED: ["Refusée", "company-status-rejected"],
  CONFIRMED: ["Confirmée", "company-status-accepted"],
  DECLINED: ["Déclinée", "company-status-closed"],
  WITHDRAWN: ["Retirée", "company-status-closed"],
};

const ACTION_LABELS = {
  in_progress: "Passer en cours",
  accept: "Accepter",
  reject: "Refuser",
};

function actionsFor(status) {
  if (status === "PENDING") return ["accept", "reject"];
  if (status === "VIEWED") return ["in_progress", "accept", "reject"];
  if (status === "IN_PROGRESS") return ["accept", "reject"];
  if (status === "ACCEPTED") return ["reject"];
  return [];
}

function needsAttention(status) {
  return ["PENDING", "VIEWED", "IN_PROGRESS"].includes(status);
}

function StatusBadge({ status }) {
  const [label, className] = APPLICATION_LABELS[status] || [status, ""];
  return <span className={`company-status ${className}`}>{label}</span>;
}

function SkeletonList() {
  return (
    <div className="company-applicant-skeleton" aria-label="Chargement des candidatures">
      {[0, 1, 2].map((item) => <div className="company-skeleton-row" key={item} />)}
    </div>
  );
}

export default function CompanyApplications() {
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedOfferId = searchParams.get("offer") || "";
  const {
    offers,
    offersLoading,
    offersError,
    refreshOffers,
    applicationCache,
    applicationLoads,
    loadApplications,
    performApplicationAction,
  } = useCompany();
  const [loadFailure, setLoadFailure] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [pendingAction, setPendingAction] = useState(null);
  const [acting, setActing] = useState(false);

  useEffect(() => {
    if (selectedOfferId) {
      Promise.resolve()
        .then(() => loadApplications(selectedOfferId))
        .catch((error) => setLoadFailure({ offerId: selectedOfferId, error }));
    }
  }, [selectedOfferId, loadApplications]);

  const selectedOffer = offers.find((offer) => offer.offerId === selectedOfferId);
  const selectedCache = applicationCache[selectedOfferId];
  const isLoading = Boolean(selectedOfferId && applicationLoads[selectedOfferId]);
  const loadError =
    loadFailure?.offerId === selectedOfferId ? loadFailure.error : null;

  function selectOffer(offerId) {
    setActionError(null);
    setLoadFailure(null);
    setPendingAction(null);
    setSearchParams(offerId ? { offer: offerId } : {});
  }

  async function reloadSelected() {
    if (!selectedOfferId) return;
    setLoadFailure(null);
    try {
      await loadApplications(selectedOfferId, { refresh: true });
    } catch (error) {
      setLoadFailure({ offerId: selectedOfferId, error });
    }
  }

  async function confirmAction() {
    if (!pendingAction || !selectedOfferId || acting) return;
    const { studentId, action } = pendingAction;
    setActing(true);
    setActionError(null);
    try {
      await performApplicationAction(selectedOfferId, studentId, action);
      setPendingAction(null);
    } catch (error) {
      setActionError(error);
      if (error.status === 409) {
        try {
          await loadApplications(selectedOfferId, { refresh: true });
        } catch (reloadError) {
          setLoadFailure({ offerId: selectedOfferId, error: reloadError });
        }
      }
    } finally {
      setActing(false);
    }
  }

  return (
    <div className="company-page company-applications-page">
      <div className="company-page-heading">
        <div>
          <p className="company-eyebrow">RECRUTEMENT</p>
          <div className="company-page-title">Candidatures</div>
          <p className="company-muted">Sélectionnez une offre pour consulter les candidatures reçues.</p>
        </div>
        {selectedOfferId && (
          <button
            type="button"
            className="company-button company-button-secondary"
            onClick={reloadSelected}
            disabled={isLoading}
            title={isLoading ? "Actualisation en cours" : undefined}
          >
            {isLoading ? <LoaderCircle className="spinner" size={16} /> : <RefreshCw size={16} />}
            Actualiser
          </button>
        )}
      </div>
      <div className="company-applications-layout">
        <aside className="company-panel company-offer-selector">
          <div className="company-selector-heading">
            <div className="company-section-title">Mes offres</div>
            <span>{offersLoading ? "…" : offers.length}</span>
          </div>
          {offersLoading ? (
            <SkeletonList />
          ) : offersError ? (
            <div className="company-selector-empty">
              <span>Impossible de charger les offres.</span>
              <button type="button" className="company-text-link" onClick={() => refreshOffers().catch(() => {})}>
                Réessayer
              </button>
            </div>
          ) : offers.length === 0 ? (
            <div className="company-selector-empty">Aucune offre disponible.</div>
          ) : (
            <div className="company-selector-list">
              {offers.map((offer) => {
                const cached = applicationCache[offer.offerId];
                const toProcess = cached?.items.filter((item) => needsAttention(item.status)).length;
                const [label, statusClass] = {
                  OPEN: ["Ouverte", "company-status-open"],
                  CLOSED: ["Clôturée", "company-status-closed"],
                  FILLED: ["Pourvue", "company-status-filled"],
                }[offer.status] || [offer.status, ""];
                return (
                  <button
                    className={`company-selector-item${selectedOfferId === offer.offerId ? " is-selected" : ""}`}
                    type="button"
                    key={offer.offerId}
                    onClick={() => selectOffer(offer.offerId)}
                  >
                    <span className="company-selector-title">{offer.title}</span>
                    <span className="company-selector-meta">
                      <span className={`company-status ${statusClass}`}>{label}</span>
                      {cached && (
                        <span className="company-selector-count">
                          {cached.items.length} candidature{cached.items.length === 1 ? "" : "s"} · {toProcess} à traiter
                        </span>
                      )}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </aside>

        <section className="company-panel company-applicant-panel" aria-live="polite">
          {!selectedOfferId ? (
            <div className="company-empty-state company-select-prompt">
              <FileText size={25} />
              <strong>Choisissez une offre</strong>
              <span>Les candidatures ne sont chargées qu’après votre sélection.</span>
            </div>
          ) : (
            <>
              {loadError && (
                <div className="company-app-error">
                  <ErrorBanner
                    title={loadError.status === 403 ? "Accès refusé" : loadError.status === 404 ? "Offre introuvable" : "Chargement impossible"}
                    message={describeCompanyError(loadError)}
                    onClose={() => setLoadFailure(null)}
                  />
                  <button type="button" className="company-button company-button-secondary" onClick={reloadSelected}>
                    Réessayer
                  </button>
                </div>
              )}
              {actionError && (
                <div className="company-app-error">
                  <ErrorBanner
                    title={actionError.status === 409 ? "Action non disponible" : actionError.status === 403 ? "Accès refusé" : actionError.status === 404 ? "Candidature introuvable" : "Action impossible"}
                    message={describeCompanyError(actionError)}
                    onClose={() => setActionError(null)}
                  />
                  <button type="button" className="company-button company-button-secondary" onClick={reloadSelected}>
                    Réessayer
                  </button>
                </div>
              )}
              <div className="company-applicant-heading">
                <div>
                  <div className="company-section-title">{selectedOffer?.title || "Candidatures de l’offre"}</div>
                  <p className="company-muted">
                    {selectedCache
                      ? `${selectedCache.items.length} candidature${selectedCache.items.length === 1 ? "" : "s"}`
                      : "Chargement des candidatures reçues"}
                  </p>
                </div>
              </div>
              {isLoading ? (
                <SkeletonList />
              ) : loadError ? null : selectedCache?.items.length ? (
                <div className="company-applicant-list">
                  {selectedCache.items.map((application) => {
                    const actions = actionsFor(application.status);
                    return (
                      <article className="company-applicant-card" key={`${application.offerId}-${application.studentId}`}>
                        <div className="company-applicant-card-top">
                          <div className="company-student-avatar">{application.studentName.slice(0, 1).toUpperCase()}</div>
                          <div className="company-applicant-name">
                            <strong>{application.studentName}</strong>
                            <small>Reçue le {application.createdAt ? new Date(application.createdAt).toLocaleDateString("fr-FR") : "—"}</small>
                          </div>
                          <StatusBadge status={application.status} />
                        </div>
                        {/* NEEDS BACKEND (student name, specialty, skills and CV in application responses): specialty, institution, and skills are intentionally omitted. */}
                        <div className="company-applicant-card-footer">
                          <div className="company-applicant-note">
                            {application.status === "ACCEPTED" && (
                              <span>En attente de la confirmation de l’étudiant</span>
                            )}
                          </div>
                          <div className="company-applicant-actions">
                            {/* NEEDS BACKEND (student name, specialty, skills and CV in application responses): CV is unavailable in the application response. */}
                            <button
                              className="company-button company-button-secondary company-cv-button"
                              type="button"
                              disabled
                              title="CV non disponible"
                              aria-label="CV non disponible"
                            >
                              <FileText size={15} /> CV
                            </button>
                            {actions.map((action) => (
                              <button
                                className={`company-button company-app-action${action === "reject" ? " company-button-danger" : ""}`}
                                type="button"
                                key={action}
                                onClick={() => setPendingAction({
                                  studentId: application.studentId,
                                  studentName: application.studentName,
                                  action,
                                })}
                              >
                                {action === "accept" ? <Check size={15} /> : action === "reject" ? <X size={15} /> : <Clock3 size={15} />}
                                {ACTION_LABELS[action]}
                              </button>
                            ))}
                          </div>
                        </div>
                      </article>
                    );
                  })}
                </div>
              ) : (
                <div className="company-empty-state company-applications-empty">
                  <FileText size={24} />
                  <strong>Aucune candidature pour cette offre</strong>
                  <span>Les nouvelles candidatures apparaîtront ici.</span>
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {pendingAction && (
        <div className="company-dialog-backdrop" role="presentation">
          <section className="company-dialog" role="dialog" aria-modal="true" aria-labelledby="application-action-title">
            <div id="application-action-title" className="company-section-title">Confirmer l’action</div>
            <p>
              {pendingAction.action === "accept"
                ? `Accepter la candidature de ${pendingAction.studentName} ?`
                : pendingAction.action === "reject"
                  ? `Refuser la candidature de ${pendingAction.studentName} ?`
                  : `Passer la candidature de ${pendingAction.studentName} en cours ?`}
            </p>
            <div className="company-dialog-actions">
              <button type="button" className="company-button company-button-secondary" onClick={() => setPendingAction(null)} disabled={acting} title={acting ? "Action en cours" : undefined}>Annuler</button>
              <button type="button" className="company-button" onClick={confirmAction} disabled={acting} title={acting ? "Action en cours" : undefined}>
                {acting ? <LoaderCircle className="spinner" size={16} /> : null}
                {acting ? "Mise à jour…" : "Confirmer"}
              </button>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
