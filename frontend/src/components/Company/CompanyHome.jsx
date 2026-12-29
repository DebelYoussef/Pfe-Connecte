import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowUpRight,
  BookOpen,
  BriefcaseBusiness,
  FileCheck2,
  FileSignature,
  FileText,
  Plus,
} from "lucide-react";
import { Link } from "react-router-dom";
import { getUser } from "../../auth";
import ErrorBanner from "../../components/ErrorBanner";
import EmptyState from "../../components/ui/EmptyState";
import Skeleton from "../../components/ui/Skeleton";
import StatusBadge from "../../components/ui/StatusBadge";
import {
  listCompanyNotifications,
  listAllMyInterns,
} from "../../services.company";
import {
  listAllReports,
  REPORTS_CHANGED_EVENT,
} from "../../services.reports";
import { useCompanyData } from "./CompanyDataContext";
import {
  countCompanyConventionActions,
  getCompanyConventionAction,
} from "../../lib/companyConventionSummary";

const notificationRoutes = {
  APPLICATION: (id) => `/company/candidatures?offer=${encodeURIComponent(id)}`,
  CONVENTION: (id) => `/company/conventions/${encodeURIComponent(id)}`,
  JOURNAL: () => "/company/journaux",
  REPORT: () => "/company/rapports",
  OFFER: (id) => `/company/offres/${encodeURIComponent(id)}`,
};

const formatDate = (date) =>
  new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short" }).format(
    new Date(date),
  );

function initials(name = "") {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0])
    .join("")
    .toLocaleUpperCase("fr");
}

function LoadingRows({ count = 3 }) {
  return (
    <div aria-busy="true" className="company-loading-rows">
      {Array.from({ length: count }, (_, index) => (
        <div className="company-loading-row" key={index}>
          <Skeleton className="company-loading-avatar" />
          <span>
            <Skeleton className="company-loading-title" />
            <Skeleton className="company-loading-detail" />
          </span>
          <Skeleton className="company-loading-status" />
        </div>
      ))}
    </div>
  );
}

function DashboardSection({ title, to, children }) {
  return (
    <section className="company-dashboard-section">
      <div className="company-dashboard-section-heading">
        <h3>{title}</h3>
        <Link to={to}>Voir tout</Link>
      </div>
      {children}
    </section>
  );
}

export default function CompanyHome() {
  const {
    offers,
    offersLoading,
    offersError,
    refreshOffers,
    conventions,
    conventionsLoading,
    conventionsError,
  } = useCompanyData();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [reportsState, setReportsState] = useState({
    loading: true,
    error: null,
    items: [],
  });
  const [attempt, setAttempt] = useState(0);
  const user = getUser() || {};
  const displayName =
    user.companyName?.trim() ||
    [user.firstName, user.lastName].filter(Boolean).join(" ") ||
    user.email ||
    "";

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [interns, notifications] = await Promise.all([
        listAllMyInterns(),
        listCompanyNotifications({ limit: 100 }),
      ]);
      setData({
        journals: interns.flatMap((intern) => intern.journals),
        journalCountAvailable: interns.every(
          (intern) => !intern.journalHasMore,
        ),
        notifications: notifications.items,
      });
    } catch (loadError) {
      setError(loadError);
    } finally {
      setLoading(false);
    }
  }, []);

  const loadReports = useCallback(async () => {
    setReportsState((current) => ({ ...current, loading: true, error: null }));
    try {
      const items = await listAllReports({ scope: "pending" });
      setReportsState({ loading: false, error: null, items });
    } catch (reportError) {
      setReportsState((current) => ({
        ...current,
        loading: false,
        error: reportError,
      }));
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => {
      if (active) load();
    });
    return () => {
      active = false;
    };
  }, [load, attempt]);

  useEffect(() => {
    void loadReports();
    window.addEventListener(REPORTS_CHANGED_EVENT, loadReports);
    return () => window.removeEventListener(REPORTS_CHANGED_EVENT, loadReports);
  }, [loadReports]);

  useEffect(() => {
    document.title = "Accueil entreprise · PFE Connect";
  }, []);

  const derived = useMemo(() => {
    if (!data || conventionsLoading || conventionsError) return null;
    const conventionActions = conventions.filter((convention) =>
      ["TO_COMPLETE", "TO_SIGN"].includes(
        getCompanyConventionAction(convention, user.userId),
      ),
    );
    const journalsToReview = data.journals.filter(
      (journal) => journal.state === "SUBMITTED",
    );
    return {
      conventionActions,
      conventionActionCount: countCompanyConventionActions(
        conventions,
        user.userId,
      ),
      journalsToReview,
      journalCountAvailable: data.journalCountAvailable,
      recentNotifications: [...data.notifications]
        .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
        .slice(0, 5),
    };
  }, [conventions, conventionsError, conventionsLoading, data, user.userId]);

  const retry = () => setAttempt((value) => value + 1);
  const openOffers = offers.filter((offer) => offer.status === "OPEN");
  const statCards = derived
    ? [
        { label: "Offres ouvertes", value: openOffers.length, to: "/company/offres", icon: BriefcaseBusiness },
        { label: "Voir les candidatures", to: "/company/candidatures", icon: FileCheck2, linkOnly: true },
        { label: "Conventions à traiter", value: derived.conventionActionCount, to: "/company/conventions", icon: FileSignature },
        {
          label: "Rapports à examiner",
          value: reportsState.loading || reportsState.error
            ? "—"
            : reportsState.items.length,
          to: "/company/rapports",
          icon: FileText,
        },
      ]
    : [];

  return (
    <div className="company-dashboard">
      <section className="company-dashboard-hero">
        <div>
          <p className="company-dashboard-eyebrow">Espace entreprise</p>
          <h1>Bonjour, {displayName}</h1>
          <p>Suivez vos offres et accompagnez les candidatures en cours.</p>
          <Link className="company-primary-link" to="/company/offres/nouvelle">
            <Plus size={17} aria-hidden="true" />
            Publier une offre
          </Link>
        </div>
      </section>

      {error && (
        <ErrorBanner
          title="Impossible de charger le tableau de bord"
          message="Certains éléments du tableau de bord n’ont pas pu être chargés. Vérifiez votre connexion puis réessayez."
          onRetry={retry}
        />
      )}
      {reportsState.error && (
        <ErrorBanner
          title="Impossible de charger les rapports à examiner"
          message={reportsState.error.message || "Veuillez réessayer."}
          onRetry={() => void loadReports()}
        />
      )}
      {offersError && (
        <ErrorBanner
          title={offersError.status === 403 ? "Accès refusé" : offersError.status === 404 ? "Offres introuvables" : "Impossible de charger les offres"}
          message={offersError.message || "Veuillez réessayer."}
          onRetry={() => refreshOffers().catch(() => {})}
        />
      )}
      <section className="company-dashboard-stats" aria-label="Indicateurs">
        {loading || offersLoading || offersError || conventionsLoading || conventionsError
          ? Array.from({ length: 4 }, (_, index) => (
              <div className="company-dashboard-stat" key={index}>
                <Skeleton className="company-stat-number" />
                <Skeleton className="company-stat-label" />
              </div>
            ))
          : statCards.map(({ label, value, to, icon: Icon, linkOnly }) => (
              <Link className="company-dashboard-stat" to={to} key={label}>
                <span className="company-dashboard-stat-icon">
                  <Icon size={18} aria-hidden="true" />
                </span>
                <span className="company-dashboard-stat-copy">
                  {!linkOnly && <strong>{value}</strong>}
                  <span>{label}</span>
                </span>
                <ArrowUpRight size={16} aria-hidden="true" />
              </Link>
            ))}
      </section>

      <div className="company-dashboard-columns">
        <div className="company-dashboard-main">
          <DashboardSection title="Offres ouvertes" to="/company/offres">
            {offersLoading ? (
              <LoadingRows count={3} />
            ) : offersError ? null : openOffers.length ? (
              <ul className="company-dashboard-list">
                {openOffers.slice(0, 5).map((offer) => (
                  <li key={offer.offerId}>
                    <Link className="company-dashboard-list-link" to={`/company/offres/${offer.offerId}`}>
                      <span className="company-student-avatar"><BriefcaseBusiness size={17} aria-hidden="true" /></span>
                      <span className="company-dashboard-row-copy">
                        <strong>{offer.title}</strong>
                        <span>{offer.gouvernorat}</span>
                      </span>
                      <StatusBadge status={offer.status} />
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                title="Aucune offre ouverte"
                message="Les offres ouvertes apparaîtront ici."
                actionLabel="Publier une offre"
                actionTo="/company/offres/nouvelle"
              />
            )}
          </DashboardSection>

          <DashboardSection title="Candidatures" to="/company/candidatures">
            {/* NEEDS BACKEND (application count endpoint without the viewed side effect) */}
            <p>Consultez les candidatures d’une offre que vous sélectionnez.</p>
            <Link className="company-small-link" to="/company/candidatures">Voir les candidatures</Link>
          </DashboardSection>

          <DashboardSection title="Conventions à traiter" to="/company/conventions">
            {loading ? (
              <LoadingRows count={2} />
            ) : error ? null : derived?.conventionActions.length ? (
              <ul className="company-dashboard-list">
                {derived.conventionActions.map((convention) => (
                  <li key={convention.conventionId}>
                    <div className="company-dashboard-list-link">
                      <span className="company-student-avatar">{initials(convention.studentName)}</span>
                      <span className="company-dashboard-row-copy">
                        <strong>{convention.studentName}</strong>
                        <span>{convention.offerTitle}</span>
                      </span>
                      <span className="company-dashboard-row-meta">
                        <time dateTime={convention.createdAt}>{formatDate(convention.createdAt)}</time>
                        <Link className="company-small-link" to={`/company/conventions/${convention.conventionId}`}>
                          Voir
                        </Link>
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                title="Aucune convention à traiter"
                message="Les conventions à compléter ou à signer apparaîtront ici."
                actionLabel="Voir les candidatures"
                actionTo="/company/candidatures"
              />
            )}
          </DashboardSection>

        </div>

        <aside className="company-dashboard-aside">
          <section className="company-dashboard-section">
            <div className="company-dashboard-section-heading">
              <h3>À traiter</h3>
            </div>
            {loading ? (
              <LoadingRows count={4} />
            ) : error ? null : (
              <ul className="company-task-list">
                <li><Link to="/company/candidatures"><FileCheck2 size={17} aria-hidden="true" /><span>Voir les candidatures</span></Link></li>
                <li><Link to="/company/conventions"><FileSignature size={17} aria-hidden="true" /><span>Conventions</span><strong>{derived?.conventionActionCount ?? 0}</strong></Link></li>
                <li><Link to="/company/journaux"><BookOpen size={17} aria-hidden="true" /><span>Journaux</span><strong>{derived?.journalCountAvailable ? derived.journalsToReview.length : "—"}</strong></Link></li>
                <li><Link to="/company/rapports"><FileText size={17} aria-hidden="true" /><span>Rapports</span><strong>{reportsState.loading || reportsState.error ? "—" : reportsState.items.length}</strong></Link></li>
              </ul>
            )}
          </section>

          <DashboardSection title="Activité récente" to="/company/notifications">
            {loading ? (
              <LoadingRows count={4} />
            ) : error ? null : derived?.recentNotifications.length ? (
              <ul className="company-activity-list">
                {derived.recentNotifications.map((notification) => (
                  <li key={notification.id}>
                    <Link
                      to={notificationRoutes[notification.refType]?.(notification.refId) || "/company/notifications"}
                      className={notification.read ? "" : "unread"}
                    >
                      <span className="company-activity-dot" aria-hidden="true" />
                      <span>
                        <strong>{notification.title}</strong>
                        <time dateTime={notification.createdAt}>{formatDate(notification.createdAt)}</time>
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                title="Aucune activité récente"
                message="Les notifications apparaîtront ici."
                actionLabel="Voir les offres"
                actionTo="/company/offres"
              />
            )}
          </DashboardSection>
        </aside>
      </div>

    </div>
  );
}
