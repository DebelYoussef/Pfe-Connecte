import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { CalendarDays, FileText, Search, User } from "lucide-react";
import ErrorBanner, { getErrorBanner } from "../../components/ErrorBanner";
import ConfirmDialog from "../../components/ui/ConfirmDialog";
import EmptyState from "../../components/ui/EmptyState";
import PageHeader from "../../components/ui/PageHeader";
import Skeleton from "../../components/ui/Skeleton";
import StatusBadge from "../../components/ui/StatusBadge";
import Toast from "../../components/ui/Toast";
import Tooltip from "../../components/ui/Tooltip";
import {
  actOnApplication,
  getCandidateCvUrl,
  listOfferApplications,
} from "../../services.company";
import { useCompanyData } from "./CompanyDataContext";

const APPLICATION_STATUSES = [
  "PENDING",
  "VIEWED",
  "IN_PROGRESS",
  "ACCEPTED",
  "REJECTED",
  "CONFIRMED",
  "DECLINED",
  "WITHDRAWN",
];
const FILTERS = [
  { value: "ALL", label: "Toutes", statuses: APPLICATION_STATUSES },
  { value: "PROCESSING", label: "À traiter", statuses: ["PENDING", "VIEWED"] },
  { value: "IN_PROGRESS", label: "En cours", statuses: ["IN_PROGRESS"] },
  { value: "ACCEPTED", label: "Acceptées", statuses: ["ACCEPTED"] },
  {
    value: "COMPLETED",
    label: "Terminées",
    statuses: ["REJECTED", "DECLINED", "WITHDRAWN", "CONFIRMED"],
  },
];
const PROGRESS_STEPS = [
  { status: "PENDING", label: "Envoyée" },
  { status: "VIEWED", label: "Vue" },
  { status: "IN_PROGRESS", label: "En cours" },
  { status: "ACCEPTED", label: "Acceptée" },
  { status: "CONFIRMED", label: "Confirmée" },
];
const PROGRESS_INDEX = {
  PENDING: 0,
  VIEWED: 1,
  IN_PROGRESS: 2,
  ACCEPTED: 3,
  CONFIRMED: 4,
  REJECTED: 0,
  DECLINED: 3,
  WITHDRAWN: 0,
};

function initials(name = "") {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toLocaleUpperCase("fr");
}

function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : new Intl.DateTimeFormat("fr-FR", {
        day: "numeric",
        month: "long",
        year: "numeric",
      }).format(date);
}

function ApplicationSkeleton() {
  return (
    <div className="company-applicant-skeleton" aria-busy="true">
      {Array.from({ length: 3 }, (_, index) => (
        <article className="company-applicant-skeleton-card" key={index}>
          <Skeleton className="company-applicant-skeleton-avatar" />
          <span>
            <Skeleton className="company-applicant-skeleton-title" />
            <Skeleton className="company-applicant-skeleton-detail" />
            <Skeleton className="company-applicant-skeleton-skills" />
          </span>
          <Skeleton className="company-applicant-skeleton-status" />
        </article>
      ))}
    </div>
  );
}

export default function CompanyApplications() {
  const { offers, offersLoading, offersError, refreshOffers, applicationCounts } =
    useCompanyData();
  const [searchParams, setSearchParams] = useSearchParams();
  const requestedOfferId = searchParams.get("offer");
  const [applicationsRetry, setApplicationsRetry] = useState(0);
  const preserveApplicationError = useRef(false);
  const [applications, setApplications] = useState([]);
  const [applicationsLoading, setApplicationsLoading] = useState(false);
  const [error, setError] = useState(null);
  const [filter, setFilter] = useState("ALL");
  const [search, setSearch] = useState("");
  const [dialog, setDialog] = useState(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState("");
  const [cvError, setCvError] = useState(null);
  const [openingCvFor, setOpeningCvFor] = useState("");

  useEffect(() => {
    document.title = "Candidatures · PFE Connect";
  }, []);

  const selectedOffer = offers.find((offer) => offer.offerId === requestedOfferId);
  const selectedOfferId = selectedOffer?.offerId || "";

  useEffect(() => {
    if (!offersLoading && requestedOfferId && !selectedOffer) {
      setSearchParams(
        (previous) => {
          const next = new URLSearchParams(previous);
          next.delete("offer");
          return next;
        },
        { replace: true },
      );
    }
  }, [offersLoading, requestedOfferId, selectedOffer, setSearchParams]);

  useEffect(() => {
    let active = true;
    if (!selectedOfferId) {
      Promise.resolve().then(() => {
        if (active) {
          setApplications([]);
          setApplicationsLoading(false);
        }
      });
      return () => {
        active = false;
      };
    }

    async function loadSelectedApplications() {
      setApplicationsLoading(true);
      const keepError = preserveApplicationError.current;
      if (!keepError) setError(null);
      try {
        const allApplications = [];
        let cursor = null;
        let firstPage = true;
        do {
          const page = await listOfferApplications(selectedOfferId, {
            limit: 100,
            cursor,
            refresh: firstPage && applicationsRetry > 0,
          });
          allApplications.push(...page.items);
          cursor = page.nextCursor;
          firstPage = false;
        } while (cursor);
        if (active) {
          setApplications(allApplications);
          if (!keepError) setError(null);
          preserveApplicationError.current = false;
        }
      } catch (loadError) {
        if (active) {
          setError(loadError);
          preserveApplicationError.current = false;
        }
      } finally {
        if (active) setApplicationsLoading(false);
      }
    }

    loadSelectedApplications();
    return () => {
      active = false;
    };
  }, [applicationsRetry, selectedOfferId]);

  const counts = useMemo(() => {
    const result = Object.fromEntries(
      APPLICATION_STATUSES.map((status) => [status, 0]),
    );
    for (const application of applications) {
      if (result[application.status] !== undefined) result[application.status] += 1;
    }
    return { ...result, total: applications.length };
  }, [applications]);

  const visibleApplications = useMemo(() => {
    const selectedFilter = FILTERS.find((item) => item.value === filter);
    const query = search.trim().toLocaleLowerCase("fr");
    return applications.filter(
      (application) =>
        selectedFilter.statuses.includes(application.status) &&
        application.studentName.toLocaleLowerCase("fr").includes(query),
    );
  }, [applications, filter, search]);

  function selectOffer(offerId) {
    setFilter("ALL");
    setSearch("");
    setError(null);
    setApplications([]);
    setApplicationsRetry(0);
    preserveApplicationError.current = false;
    setSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      next.set("offer", offerId);
      return next;
    });
  }

  function retry() {
    if (selectedOfferId) {
      setError(null);
      preserveApplicationError.current = false;
      setApplicationsRetry((value) => value + 1);
    }
  }

  async function openCandidateCv(application) {
    const downloadWindow = window.open("about:blank", "_blank");
    if (downloadWindow) downloadWindow.opener = null;
    setCvError(null);
    setOpeningCvFor(application.studentId);
    try {
      const { url } = await getCandidateCvUrl(
        application.offerId,
        application.studentId,
      );
      if (downloadWindow) downloadWindow.location.href = url;
      else window.open(url, "_blank", "noopener,noreferrer");
    } catch (downloadError) {
      downloadWindow?.close();
      if (downloadError?.status === 404) {
        setToast("CV non disponible");
      } else {
        setCvError({ error: downloadError, application });
      }
    } finally {
      setOpeningCvFor("");
    }
  }

  async function runAction(application, action) {
    if (busy) return;
    setBusy(true);
    try {
      const updated = await actOnApplication(
        application.offerId,
        application.studentId,
        action,
      );
      setError(null);
      setDialog(null);
      setApplications((current) =>
        current.map((item) =>
          item.studentId === updated.studentId ? updated : item,
        ),
      );
      setToast(
        action === "in_progress"
          ? "La candidature est passée en cours."
          : action === "accept"
            ? "La candidature a été acceptée."
            : "La candidature a été refusée.",
      );
    } catch (actionError) {
      setDialog(null);
      setError(actionError);
      if (actionError.status === 409) {
        preserveApplicationError.current = true;
        setApplicationsRetry((value) => value + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="company-applications-page">
      <PageHeader
        eyebrow="Espace entreprise"
        title="Candidatures"
        subtitle="Examinez les candidatures et suivez chaque étape de recrutement."
      />

      {offersError && (
        <ErrorBanner
          title={offersError.status === 403 ? "Accès refusé" : offersError.status === 404 ? "Offres introuvables" : "Impossible de charger les offres"}
          message={offersError.message || "Veuillez réessayer."}
          onRetry={() => refreshOffers().catch(() => {})}
        />
      )}
      {error && (
        <ErrorBanner
          title={
            error.status === 403
              ? "Accès refusé"
              : error.status === 404
                ? "Candidatures introuvables"
                : "Impossible de charger ou modifier les candidatures"
          }
          message={error.message || "Veuillez réessayer."}
          onRetry={retry}
        />
      )}
      {cvError && (
        <ErrorBanner
          title={getErrorBanner(cvError.error).title}
          message={getErrorBanner(cvError.error).message}
          onRetry={() => void openCandidateCv(cvError.application)}
          onClose={() => setCvError(null)}
        />
      )}

      <div className="company-applications-layout">
        <aside className="company-applications-offers">
          <h3>Mes offres</h3>
          {offersLoading ? (
            <div className="company-applications-offer-skeletons" aria-busy="true">
              {Array.from({ length: 4 }, (_, index) => (
                <Skeleton className="company-applications-offer-skeleton" key={index} />
              ))}
            </div>
          ) : offersError ? null : offers.length ? (
            <ul className="company-applications-offer-list">
              {offers.map((offer) => {
                const offerCounts = applicationCounts[offer.offerId];
                return (
                  <li key={offer.offerId}>
                    <button
                      type="button"
                      className={
                        offer.offerId === selectedOfferId
                          ? "company-applications-offer selected"
                          : "company-applications-offer"
                      }
                      aria-pressed={offer.offerId === selectedOfferId}
                      onClick={() => selectOffer(offer.offerId)}
                    >
                      <strong>{offer.title}</strong>
                      <StatusBadge
                        status={offer.status}
                        label={offer.status === "CLOSED" ? "Clôturée" : undefined}
                      />
                      {offerCounts && (
                        <>
                          <span>
                            {offerCounts.total}{" "}
                            {offerCounts.total > 1 ? "candidatures" : "candidature"}
                          </span>
                          <small>{offerCounts.toProcess} à traiter</small>
                        </>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <EmptyState
              title="Aucune offre publiée"
              message="Publiez une offre pour recevoir des candidatures."
              actionLabel="Publier une offre"
              actionTo="/company/offres/nouvelle"
            />
          )}
        </aside>

        <div className="company-applications-results">
          {selectedOffer && (
            <div className="company-applications-selected-offer">
              <div>
                <p>Offre sélectionnée</p>
                <h3>{selectedOffer.title}</h3>
              </div>
              <Link
                className="company-small-link"
                to={`/company/offres/${selectedOffer.offerId}`}
              >
                Voir l’offre
              </Link>
            </div>
          )}

          {selectedOffer && (
            <div className="company-applications-filters">
              <div
                className="company-applications-tabs"
                role="tablist"
                aria-label="Filtrer les candidatures par statut"
              >
                {FILTERS.map((item) => {
                  const count = item.statuses.reduce(
                    (total, status) => total + counts[status],
                    0,
                  );
                  return (
                    <button
                      key={item.value}
                      type="button"
                      role="tab"
                      aria-selected={filter === item.value}
                      className={filter === item.value ? "active" : ""}
                      onClick={() => setFilter(item.value)}
                    >
                      {item.label}
                      <span>{count}</span>
                    </button>
                  );
                })}
              </div>
              <label className="company-applications-search">
                <Search size={16} aria-hidden="true" />
                <span className="sr-only">Rechercher par nom d’étudiant</span>
                <input
                  type="search"
                  placeholder="Rechercher un étudiant"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
            </div>
          )}

          {offersLoading || applicationsLoading ? (
            <ApplicationSkeleton />
          ) : offersError ? null : !selectedOffer ? (
            <EmptyState
              title={offers.length ? "Sélectionnez une offre" : "Aucune offre à consulter"}
              message={
                offers.length
                  ? "Choisissez une offre pour consulter ses candidatures."
                  : "Publiez une offre pour commencer à recevoir des candidatures."
              }
              actionLabel={offers.length ? undefined : "Publier une offre"}
              actionTo={offers.length ? undefined : "/company/offres/nouvelle"}
            />
          ) : error?.status === 403 || error?.status === 404 ? (
            <EmptyState
              title={error.status === 403 ? "Accès refusé" : "Candidatures introuvables"}
              message={error.message}
            />
          ) : visibleApplications.length ? (
            <div className="company-applicant-list" role="tabpanel">
              {visibleApplications.map((application) => {
                const progressIndex = PROGRESS_INDEX[application.status] ?? -1;
                const isRejected = application.status === "REJECTED";
                return (
                  <article
                    className="company-applicant-card"
                    key={`${application.offerId}-${application.studentId}`}
                  >
                    <div className="company-applicant-heading">
                      <span className="company-applicant-avatar" aria-hidden="true">
                        {initials(application.studentName)}
                      </span>
                      <div className="company-applicant-name">
                        <h3>{application.studentName}</h3>
                      </div>
                      <StatusBadge status={application.status} />
                    </div>

                    <div className="company-applicant-meta">
                      <span>
                        <CalendarDays size={14} aria-hidden="true" />
                        Candidature envoyée le {formatDate(application.createdAt)}
                      </span>
                    </div>

                    <div
                      className={`company-application-progress${isRejected ? " rejected" : ""}`}
                      role="img"
                      aria-label={`Progression : ${application.status}`}
                    >
                      {PROGRESS_STEPS.map((step, index) => (
                        <span
                          className={[
                            "company-application-progress-step",
                            progressIndex >= index &&
                            (!isRejected || index === 0)
                              ? "reached"
                              : "",
                            application.status === step.status ? "current" : "",
                          ]
                            .filter(Boolean)
                            .join(" ")}
                          key={step.status}
                        >
                          <i aria-hidden="true" />
                          <small>{step.label}</small>
                        </span>
                      ))}
                    </div>

                    <div className="company-applicant-actions">
                      <Link
                        className="company-secondary-button"
                        to={`/company/candidatures/${encodeURIComponent(application.offerId)}/${encodeURIComponent(application.studentId)}`}
                      >
                        <User size={15} aria-hidden="true" />
                        Voir le profil
                      </Link>
                      {application.cvAvailable === true ? (
                        <button
                          className="company-secondary-button"
                          type="button"
                          disabled={openingCvFor === application.studentId}
                          title={
                            openingCvFor === application.studentId
                              ? "Ouverture du CV…"
                              : undefined
                          }
                          onClick={() => void openCandidateCv(application)}
                        >
                          <FileText size={15} aria-hidden="true" />
                          CV
                        </button>
                      ) : (
                        <Tooltip content="Le candidat n'a pas déposé de CV">
                          <span>
                            <button
                              className="company-secondary-button"
                              type="button"
                              disabled
                              title="Le candidat n'a pas déposé de CV"
                            >
                              <FileText size={15} aria-hidden="true" />
                              CV
                            </button>
                          </span>
                        </Tooltip>
                      )}

                      {application.status === "VIEWED" && (
                        <button
                          className="company-secondary-button"
                          type="button"
                          disabled={busy}
                          title={busy ? "Une action est en cours." : undefined}
                          onClick={() => runAction(application, "in_progress")}
                        >
                          Passer en cours
                        </button>
                      )}
                      {["PENDING", "VIEWED"].includes(application.status) && (
                        <>
                          <button
                            className="company-primary-button"
                            type="button"
                            disabled={busy}
                            title={busy ? "Une action est en cours." : undefined}
                            onClick={() => setDialog({ application, action: "accept" })}
                          >
                            Accepter
                          </button>
                          <button
                            className="company-danger-button"
                            type="button"
                            disabled={busy}
                            title={busy ? "Une action est en cours." : undefined}
                            onClick={() => setDialog({ application, action: "reject" })}
                          >
                            Refuser
                          </button>
                        </>
                      )}
                      {application.status === "IN_PROGRESS" && (
                        <>
                          <button
                            className="company-primary-button"
                            type="button"
                            disabled={busy}
                            title={busy ? "Une action est en cours." : undefined}
                            onClick={() => setDialog({ application, action: "accept" })}
                          >
                            Accepter
                          </button>
                          <button
                            className="company-danger-button"
                            type="button"
                            disabled={busy}
                            title={busy ? "Une action est en cours." : undefined}
                            onClick={() => setDialog({ application, action: "reject" })}
                          >
                            Refuser
                          </button>
                        </>
                      )}
                      {application.status === "ACCEPTED" && (
                        <>
                          <button
                            className="company-danger-button"
                            type="button"
                            disabled={busy}
                            title={busy ? "Une action est en cours." : undefined}
                            onClick={() => setDialog({ application, action: "reject" })}
                          >
                            Refuser
                          </button>
                          <span className="company-application-waiting">
                            En attente de la confirmation de l’étudiant
                          </span>
                        </>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          ) : (
            <EmptyState
              title={
                counts.total
                  ? "Aucune candidature ne correspond"
                  : "Aucune candidature reçue"
              }
              message={
                counts.total
                  ? "Essayez une autre recherche ou un autre statut."
                  : "Les candidatures reçues pour cette offre apparaîtront ici."
              }
              actionLabel={counts.total ? "Voir les offres" : "Publier une offre"}
              actionTo={
                counts.total ? "/company/offres" : "/company/offres/nouvelle"
              }
            />
          )}
        </div>
      </div>

      {dialog && (
        <ConfirmDialog
          open
          title={
            dialog.action === "accept"
              ? "Accepter cette candidature ?"
              : "Refuser cette candidature ?"
          }
          body={
            dialog.action === "accept"
              ? "L’étudiant devra confirmer cette proposition."
              : "L’étudiant sera notifié et libérera une de ses 5 candidatures."
          }
          confirmLabel={
            busy
              ? "Mise à jour…"
              : dialog.action === "accept"
                ? "Accepter"
                : "Refuser"
          }
          confirmDisabled={busy}
          confirmTooltip={busy ? "Une action est en cours." : undefined}
          onCancel={() => setDialog(null)}
          onConfirm={() => runAction(dialog.application, dialog.action)}
        />
      )}
      {toast && <Toast message={toast} onClose={() => setToast("")} />}
    </section>
  );
}
