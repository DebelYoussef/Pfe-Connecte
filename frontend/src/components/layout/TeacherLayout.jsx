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

const notificationService = {
  listNotifications: listTeacherNotifications,
  markNotificationRead: markTeacherNotificationRead,
  markAllRead: markAllTeacherNotificationsRead,
};

export default function TeacherLayout() {
  const [requestCount, setRequestCount] = useState(0);
  const [supervisionError, setSupervisionError] = useState(null);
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
      { to: "/teacher/rapports", label: "Rapports PFE", icon: FileText },
      {
        to: "/teacher/notifications",
        label: "Notifications",
        icon: Bell,
        badge: "unread",
      },
      { to: "/teacher/profil", label: "Mon profil", icon: UserRound },
    ],
    [requestCount],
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

  return (
    <AppShell
      roleLabel="Enseignant"
      navItems={navItems}
      profilePath="/teacher/profil"
      notificationRouteMap={notificationRouteMaps.ENS}
      notificationService={notificationService}
      errorBanner={supervisionError ? {
        title: "Impossible de mettre à jour le nombre de demandes",
        message: supervisionError.message || "Une erreur est survenue.",
        onRetry: () => window.dispatchEvent(new Event("pfe:teacher-data-changed")),
      } : null}
    />
  );
}
