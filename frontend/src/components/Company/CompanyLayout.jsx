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
  COMPANY_DATA_CHANGED_EVENT,
  listAllMyInterns,
  listCompanyNotifications,
  markCompanyNotificationRead,
  markAllNotificationsRead,
} from "../../services.company";
import { countCompanyConventionActions } from "../../lib/companyConventionSummary";
import { notificationRouteMaps } from "../../lib/notificationRouting";
import { CompanyDataProvider, useCompanyData } from "./CompanyDataContext";
import {
  getPendingReportCount,
  REPORTS_CHANGED_EVENT,
} from "../../services.reports";
import { getJournalErrorMessage } from "../../services.journals";

const navigation = (
  conventionsToProcess,
  journalCount,
  applicationCounts,
  reportCount,
) => [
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
    badge: reportCount,
  },
  {
    to: "/company/notifications",
    label: "Notifications",
    icon: Bell,
    badge: "unread",
  },
  { to: "/company/profil", label: "Mon profil", icon: UserRound },
];

const notificationService = {
  listNotifications: listCompanyNotifications,
  markNotificationRead: markCompanyNotificationRead,
  markAllRead: markAllNotificationsRead,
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
  const [journalCount, setJournalCount] = useState(undefined);
  const [journalError, setJournalError] = useState(null);
  const [reportCount, setReportCount] = useState(undefined);
  const [reportError, setReportError] = useState(null);

  useEffect(() => {
    setConventionsToProcess(
      conventionsLoading
        ? undefined
        : countCompanyConventionActions(conventions, conventions[0]?.companyId),
    );
  }, [conventions, conventionsLoading]);

  useEffect(() => {
    let active = true;
    const refreshJournals = async () => {
      try {
        const interns = await listAllMyInterns();
        if (active) {
          if (interns.some((intern) => intern.journalHasMore)) {
            // NEEDS BACKEND: an aggregate company journal-count endpoint is needed beyond the first page.
            setJournalCount(undefined);
            setJournalError({ code: "JOURNAL_COUNT_INCOMPLETE" });
          } else {
            setJournalCount(
              interns.reduce((total, intern) => total + intern.toValidateCount, 0),
            );
            setJournalError(null);
          }
        }
      } catch (error) {
        if (active) {
          setJournalCount(undefined);
          setJournalError(error);
        }
      }
    };
    void refreshJournals();
    window.addEventListener(COMPANY_DATA_CHANGED_EVENT, refreshJournals);
    return () => {
      active = false;
      window.removeEventListener(COMPANY_DATA_CHANGED_EVENT, refreshJournals);
    };
  }, []);

  useEffect(() => {
    let active = true;
    const refreshReports = async () => {
      try {
        const count = await getPendingReportCount();
        if (active) {
          setReportCount(count);
          setReportError(null);
        }
      } catch (error) {
        if (active) {
          setReportCount(undefined);
          setReportError(error);
        }
      }
    };
    void refreshReports();
    window.addEventListener(REPORTS_CHANGED_EVENT, refreshReports);
    return () => {
      active = false;
      window.removeEventListener(REPORTS_CHANGED_EVENT, refreshReports);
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
      {journalError && (
        <ErrorBanner
          title="Impossible de charger le nombre d’entrées à valider"
          message={getJournalErrorMessage(journalError)}
          onRetry={() => window.dispatchEvent(new Event(COMPANY_DATA_CHANGED_EVENT))}
        />
      )}
      {reportError && (
        <ErrorBanner
          title="Impossible de charger le nombre de rapports à examiner"
          message={reportError.message || "Veuillez réessayer."}
          onRetry={() => window.dispatchEvent(new Event(REPORTS_CHANGED_EVENT))}
        />
      )}
      <AppShell
        roleLabel="Entreprise"
        navItems={navigation(
          conventionsToProcess,
          journalCount,
          Object.keys(applicationCounts).length ? applicationCounts : null,
          reportCount,
        )}
        profilePath="/company/profil"
        notificationRouteMap={notificationRouteMaps.ENT}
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
