import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  BriefcaseBusiness,
  ClipboardList,
  LogOut,
  Menu,
  X,
} from "lucide-react";
import { Link, NavLink, Outlet, useNavigate } from "react-router-dom";
import { getUser, logout } from "../../auth";
import {
  actOnApplication,
  listMyOffers,
  listOfferApplications,
  REAL,
} from "../../services.company";
import ThemeToggle from "../ThemeToggle";
import ErrorBanner from "../ErrorBanner";
import { CompanyContext, describeCompanyError } from "./companyContext";
import "./Company.css";

function CompanyLayout() {
  const user = getUser();
  const navigate = useNavigate();
  const [offers, setOffers] = useState([]);
  const [offersLoading, setOffersLoading] = useState(true);
  const [offersError, setOffersError] = useState(null);
  const [applicationCache, setApplicationCache] = useState({});
  const [applicationLoads, setApplicationLoads] = useState({});
  const [mobileOpen, setMobileOpen] = useState(false);
  const requestId = useRef(0);

  const refreshOffers = useCallback(async () => {
    const id = ++requestId.current;
    setOffersLoading(true);
    setOffersError(null);
    try {
      const all = [];
      let cursor;
      do {
        const page = await listMyOffers({ limit: 50, cursor });
        all.push(...page.items);
        cursor = page.nextCursor;
      } while (cursor);
      if (id === requestId.current) setOffers(all);
    } catch (error) {
      if (id === requestId.current) setOffersError(error);
      throw error;
    } finally {
      if (id === requestId.current) setOffersLoading(false);
    }
  }, [setOffersError, setOffersLoading, setOffers]);

  useEffect(() => {
    // The effect starts the initial external data request.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    refreshOffers().catch(() => {});
  }, [refreshOffers]);

  const loadApplications = useCallback(
    async (offerId, { refresh = false } = {}) => {
      if (!refresh && applicationCache[offerId]) return applicationCache[offerId];
      setApplicationLoads((current) => ({ ...current, [offerId]: true }));
      try {
        const offersById = Object.fromEntries(
          offers.map((offer) => [offer.offerId, offer]),
        );
        const items = [];
        let cursor;
        do {
          const page = await listOfferApplications(offerId, {
            limit: 100,
            cursor,
            offersById,
          });
          items.push(...page.items);
          cursor = page.nextCursor;
        } while (cursor);
        const result = { items, loaded: true };
        setApplicationCache((current) => ({ ...current, [offerId]: result }));
        return result;
      } finally {
        setApplicationLoads((current) => ({ ...current, [offerId]: false }));
      }
    },
    [applicationCache, offers],
  );

  const performApplicationAction = useCallback(
    async (offerId, studentId, action) => {
      const offersById = Object.fromEntries(
        offers.map((offer) => [offer.offerId, offer]),
      );
      const updated = await actOnApplication(
        offerId,
        studentId,
        action,
        offersById,
      );
      setApplicationCache((current) => {
        const cached = current[offerId];
        if (!cached) return current;
        return {
          ...current,
          [offerId]: {
            ...cached,
            items: cached.items.map((item) =>
              item.studentId === studentId ? updated : item,
            ),
          },
        };
      });
      return updated;
    },
    [offers],
  );

  const counts = useMemo(() => {
    const pending = Object.values(applicationCache).reduce(
      (sum, page) =>
        sum +
        page.items.filter((item) =>
          ["PENDING", "VIEWED", "IN_PROGRESS"].includes(item.status),
        ).length,
      0,
    );
    const allApplicationsLoaded =
      offers.length === 0 ||
      offers.every((offer) => applicationCache[offer.offerId]?.loaded);
    return {
      openOffers: offers.filter((offer) => offer.status === "OPEN").length,
      pending,
      showPending: allApplicationsLoaded && offers.length > 0,
      totalOffers: offers.length,
      byStatus: {
        OPEN: offers.filter((offer) => offer.status === "OPEN").length,
        FILLED: offers.filter((offer) => offer.status === "FILLED").length,
        CLOSED: offers.filter((offer) => offer.status === "CLOSED").length,
      },
    };
  }, [applicationCache, offers]);

  const contextValue = useMemo(
    () => ({
      offers,
      offersLoading,
      offersError,
      refreshOffers,
      counts,
      applicationCache,
      applicationLoads,
      loadApplications,
      performApplicationAction,
      real: REAL,
    }),
    [
      offers,
      offersLoading,
      offersError,
      refreshOffers,
      counts,
      applicationCache,
      applicationLoads,
      loadApplications,
      performApplicationAction,
    ],
  );

  const signOut = () => {
    logout();
    navigate("/login", { replace: true });
  };

  return (
    <CompanyContext.Provider value={contextValue}>
      <div className="company-shell">
        <aside className={`company-sidebar${mobileOpen ? " is-open" : ""}`}>
          <Link className="company-brand" to="/company" onClick={() => setMobileOpen(false)}>
            <span className="company-brand-mark">PC</span>
            <span>PFE Connect</span>
          </Link>
          <div className="company-nav-label">ESPACE ENTREPRISE</div>
          <nav className="company-nav" aria-label="Navigation entreprise">
            <NavLink to="/company/offres" onClick={() => setMobileOpen(false)}>
              <BriefcaseBusiness size={18} />
              <span>Mes offres</span>
            </NavLink>
            <NavLink
              to="/company/candidatures"
              onClick={() => setMobileOpen(false)}
            >
              <ClipboardList size={18} />
              <span>Candidatures</span>
              {counts.showPending && (
                <span className="company-nav-badge">{counts.pending}</span>
              )}
            </NavLink>
          </nav>
          <div className="company-sidebar-bottom">
            <div className="company-user">
              <span className="company-avatar">
                {(user?.companyName || user?.email || "E").slice(0, 1).toUpperCase()}
              </span>
              <span className="company-user-copy">
                <strong>{user?.companyName || user?.email || "Entreprise"}</strong>
                <small>{user?.email}</small>
              </span>
            </div>
            <button type="button" className="company-logout" onClick={signOut}>
              <LogOut size={17} /> Se déconnecter
            </button>
          </div>
        </aside>
        {mobileOpen && (
          <button
            className="company-mobile-backdrop"
            type="button"
            aria-label="Fermer le menu"
            onClick={() => setMobileOpen(false)}
          />
        )}
        <main className="company-main">
          <header className="company-topbar">
            <button
              type="button"
              className="company-icon-button company-menu-toggle"
              aria-label={mobileOpen ? "Fermer le menu" : "Ouvrir le menu"}
              onClick={() => setMobileOpen((open) => !open)}
            >
              {mobileOpen ? <X size={20} /> : <Menu size={20} />}
            </button>
            <span className="company-topbar-title">Espace entreprise</span>
            <ThemeToggle />
          </header>
          {offersError && (
            <div className="company-global-error">
              <ErrorBanner
                title="Impossible de charger vos offres"
                message={describeCompanyError(offersError)}
                onClose={() => setOffersError(null)}
              />
              <button
                type="button"
                className="company-button company-button-secondary"
                onClick={() => refreshOffers().catch(() => {})}
              >
                Réessayer
              </button>
            </div>
          )}
          <section className="company-content">
            <Outlet />
          </section>
        </main>
      </div>
    </CompanyContext.Provider>
  );
}

export default CompanyLayout;
