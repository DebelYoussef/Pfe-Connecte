import { useEffect, useState } from "react";
import {
  Bell,
  BookOpen,
  BriefcaseBusiness,
  FileCheck2,
  FileSignature,
  FileText,
  LayoutDashboard,
  UserRound,
} from "lucide-react";
import AppShell from "../layout/AppShell";
import ErrorBanner from "../ErrorBanner";
import {
  getCompanyReportsToReviewCount,
  listMyInterns,
  listCompanyNotifications,
  markCompanyNotificationRead,
} from "../../services.company";
import { countCompanyConventionActions } from "../../lib/companyConventionSummary";
import { CompanyDataProvider, useCompanyData } from "./CompanyDataContext";

const navigation = (conventionsToProcess, journalCount, applicationCounts) => [
  { to: "/company", label: "Accueil", icon: LayoutDashboard, end: true },
  { to: "/company/offres", label: "Mes offres", icon: BriefcaseBusiness },
  {
    to: "/company/candidatures",
    label: "Candidatures",
    icon: FileCheck2,
    badge: applicationCounts
      ? Object.values(applicationCounts).reduce((total, item) => total + item.toProcess, 0)
      : undefined,
  },
  {
    to: "/company/conventions",
    label: "Conventions",
    icon: FileSignature,
    badge: conventionsToProcess,
  },
  { to: "/company/journaux", label: "Journaux", icon: BookOpen, badge: journalCount },
  {
    to: "/company/rapports",
    label: "Rapports",
    icon: FileText,
    badge: getCompanyReportsToReviewCount(),
  },
  {
    to: "/company/notifications",
    label: "Notifications",
    icon: Bell,
    badge: "unread",
  },
  { to: "/company/profil", label: "Mon profil", icon: UserRound },
];

const notificationRouteMap = {
  APPLICATION: "/company/candidatures?offer={refId}",
  CONVENTION: "/company/conventions/{refId}",
  JOURNAL: "/company/journaux/{refId}",
  REPORT: "/company/rapports",
  OFFER: "/company/offres/{refId}",
};

const notificationService = {
  listNotifications: listCompanyNotifications,
  markNotificationRead: markCompanyNotificationRead,
};

function CompanyLayoutContent() {
  const {
    applicationCounts,
    conventions,
    conventionsLoading,
    conventionsError,
    refreshConventions,
  } = useCompanyData();
  const [conventionsToProcess, setConventionsToProcess] = useState(undefined);
  const [journalCount, setJournalCount] = useState(0);

  useEffect(() => {
    setConventionsToProcess(
      conventionsLoading
        ? undefined
        : countCompanyConventionActions(conventions, conventions[0]?.companyId),
    );
  }, [conventions, conventionsLoading]);

  useEffect(() => {
    const refreshJournals = () => {
      listMyInterns({ limit: 100 })
      .then(({ items }) =>
        setJournalCount(
          items.reduce((total, intern) => total + (intern.toValidateCount || 0), 0),
        ),
      )
      .catch(() => setJournalCount(0));
    };
    refreshJournals();
    window.addEventListener("pfe:mock-journals-changed", refreshJournals);
    return () => {
      window.removeEventListener("pfe:mock-journals-changed", refreshJournals);
    };
  }, []);

  return (
    <>
      {conventionsError && (
        <ErrorBanner
          title="Impossible de charger le compteur des conventions"
          message={conventionsError.message || "Veuillez réessayer."}
          onRetry={() => refreshConventions().catch(() => {})}
        />
      )}
      <AppShell
        roleLabel="Entreprise"
        navItems={navigation(conventionsToProcess, journalCount, Object.keys(applicationCounts).length ? applicationCounts : null)}
        profilePath="/company/profil"
        notificationRouteMap={notificationRouteMap}
        notificationService={notificationService}
      />
    </>
  );
}

export default function CompanyLayout() {
  return (
    <CompanyDataProvider>
      <CompanyLayoutContent />
    </CompanyDataProvider>
  );
}
