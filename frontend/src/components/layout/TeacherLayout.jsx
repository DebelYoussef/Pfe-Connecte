import {
  Bell,
  FileText,
  GraduationCap,
  LayoutDashboard,
  UserRound,
  UsersRound,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import AppShell from "./AppShell";
import {
  getRequestedSupervisionCount,
  listTeacherNotifications,
  markTeacherNotificationRead,
  markAllTeacherNotificationsRead,
} from "../../services.teacher";
import { notificationRouteMaps } from "../../lib/notificationRouting";
import {
  getReportErrorMessage,
  getPendingReportCount,
  REPORTS_CHANGED_EVENT,
} from "../../services.reports";

const notificationService = {
  listNotifications: listTeacherNotifications,
  markNotificationRead: markTeacherNotificationRead,
  markAllRead: markAllTeacherNotificationsRead,
};

export default function TeacherLayout() {
  const [requestCount, setRequestCount] = useState(0);
  const [supervisionError, setSupervisionError] = useState(null);
  const [reportCount, setReportCount] = useState(undefined);
  const [reportError, setReportError] = useState(null);
  const navItems = useMemo(
    () => [
      { to: "/teacher", label: "Tableau de bord", icon: LayoutDashboard, end: true },
      { to: "/teacher/etudiants", label: "Mes étudiants", icon: UsersRound },
      {
        to: "/teacher/demandes",
        label: "Demandes d'encadrement",
        icon: GraduationCap,
        badge: requestCount,
      },
      {
        to: "/teacher/rapports",
        label: "Rapports PFE",
        icon: FileText,
        badge: reportCount,
      },
      {
        to: "/teacher/notifications",
        label: "Notifications",
        icon: Bell,
        badge: "unread",
      },
      { to: "/teacher/profil", label: "Mon profil", icon: UserRound },
    ],
    [requestCount, reportCount],
  );

  useEffect(
    () => {
      let active = true;
      const refresh = async () => {
        try {
          const count = await getRequestedSupervisionCount();
          if (active) {
            setRequestCount(count);
            setSupervisionError(null);
          }
        } catch (error) {
          if (active) setSupervisionError(error);
        }
      };
      void refresh();
      window.addEventListener("pfe:teacher-data-changed", refresh);
      return () => {
        active = false;
        window.removeEventListener("pfe:teacher-data-changed", refresh);
      };
    },
    [],
  );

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

  const countErrorMessages = [
    supervisionError && "Demandes : impossible de récupérer le nombre de demandes.",
    reportError && `Rapports : ${getReportErrorMessage(reportError)}`,
  ].filter(Boolean);

  return (
    <AppShell
      roleLabel="Enseignant"
      navItems={navItems}
      profilePath="/teacher/profil"
      notificationRouteMap={notificationRouteMaps.ENS}
      notificationService={notificationService}
      errorBanner={
        countErrorMessages.length
          ? {
              title: "Impossible de mettre à jour certains compteurs",
              message: countErrorMessages.join(" "),
              onRetry: () => {
                if (supervisionError)
                  window.dispatchEvent(new Event("pfe:teacher-data-changed"));
                if (reportError)
                  window.dispatchEvent(new Event(REPORTS_CHANGED_EVENT));
              },
            }
          : null
      }
    />
  );
}
