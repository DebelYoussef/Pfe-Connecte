import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  COMPANY_DATA_CHANGED_EVENT,
  COMPANY_APPLICATIONS_CHANGED_EVENT,
  getLoadedOfferApplicationCounts,
  listMyConventions,
  listMyOffers,
} from "../../services.company";
import { fetchAllCompanyConventions } from "../../lib/companyConventionSummary";

const CompanyDataContext = createContext(null);

export function CompanyDataProvider({ children }) {
  const { pathname } = useLocation();
  const [offers, setOffers] = useState([]);
  const [offersLoading, setOffersLoading] = useState(true);
  const [offersError, setOffersError] = useState(null);
  const [offersLoadAttempted, setOffersLoadAttempted] = useState(false);
  const [applicationCounts, setApplicationCounts] = useState({});
  const [conventions, setConventions] = useState([]);
  const [conventionsLoading, setConventionsLoading] = useState(true);
  const [conventionsError, setConventionsError] = useState(null);
  const shouldLoadOffers = [
    "/company",
    "/company/",
    "/company/offres",
    "/company/candidatures",
  ].includes(pathname);

  const refreshOffers = useCallback(async () => {
    setOffersLoading(true);
    setOffersError(null);
    try {
      const loaded = [];
      let cursor = null;
      do {
        const page = await listMyOffers({ limit: 50, cursor });
        loaded.push(...page.items);
        cursor = page.nextCursor;
      } while (cursor);
      setOffers(loaded);
      setOffersLoadAttempted(true);
      return loaded;
    } catch (error) {
      setOffersError(error);
      throw error;
    } finally {
      setOffersLoadAttempted(true);
      setOffersLoading(false);
    }
  }, []);

  const refreshApplicationCounts = useCallback(() => {
    setApplicationCounts(getLoadedOfferApplicationCounts());
  }, []);

  const refreshConventions = useCallback(async () => {
    setConventionsLoading(true);
    setConventionsError(null);
    try {
      const loaded = await fetchAllCompanyConventions(listMyConventions);
      setConventions(loaded);
      return loaded;
    } catch (error) {
      setConventionsError(error);
      throw error;
    } finally {
      setConventionsLoading(false);
    }
  }, []);

  const replaceOffer = useCallback((offer) => {
    setOffers((current) =>
      current.map((item) => item.offerId === offer.offerId ? offer : item),
    );
  }, []);

  const upsertOffer = useCallback((offer) => {
    setOffers((current) => {
      const exists = current.some((item) => item.offerId === offer.offerId);
      return exists
        ? current.map((item) => item.offerId === offer.offerId ? offer : item)
        : [offer, ...current];
    });
  }, []);

  useEffect(() => {
    let active = true;
    window.addEventListener(COMPANY_APPLICATIONS_CHANGED_EVENT, refreshApplicationCounts);
    Promise.resolve().then(() => {
      if (!active) return;
      refreshApplicationCounts();
      if (shouldLoadOffers && !offersLoadAttempted) {
        refreshOffers().catch(() => {});
      }
    });
    return () => {
      active = false;
      window.removeEventListener(COMPANY_APPLICATIONS_CHANGED_EVENT, refreshApplicationCounts);
    };
  }, [offersLoadAttempted, refreshApplicationCounts, refreshOffers, shouldLoadOffers]);

  useEffect(() => {
    const refresh = () => refreshConventions().catch(() => {});
    refresh();
    window.addEventListener(COMPANY_DATA_CHANGED_EVENT, refresh);
    window.addEventListener("focus", refresh);
    window.addEventListener("storage", refresh);
    return () => {
      window.removeEventListener(COMPANY_DATA_CHANGED_EVENT, refresh);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("storage", refresh);
    };
  }, [refreshConventions]);

  // NEEDS BACKEND (an application count per offer or a count endpoint, without the "viewed" side effect)
  const value = useMemo(
    () => ({
      offers,
      offersLoading,
      offersError,
      refreshOffers,
      replaceOffer,
      upsertOffer,
      applicationCounts,
      conventions,
      conventionsLoading,
      conventionsError,
      refreshConventions,
    }),
    [applicationCounts, conventions, conventionsError, conventionsLoading, offers, offersError, offersLoading, refreshConventions, refreshOffers, replaceOffer, upsertOffer],
  );

  return (
    <CompanyDataContext.Provider value={value}>
      {children}
    </CompanyDataContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useCompanyData() {
  const context = useContext(CompanyDataContext);
  if (!context) throw new Error("useCompanyData doit être utilisé dans CompanyDataProvider.");
  return context;
}
