import {
  Bell,
  CalendarDays,
  FileCheck2,
  FileSignature,
  LayoutDashboard,
  UserRound,
  UsersRound,
} from "lucide-react";
import { useEffect, useState } from "react";
import AppShell from "./AppShell";
import {
  fetchAllResponsibleConventions,
  getResponsibleConventionCounts,
} from "../../lib/responsableConventionSummary";
import { mapConventionError } from "../../lib/conventionErrors";
import {
  RESPONSABLE_DATA_CHANGED_EVENT,
  getWithoutSupervisorCount,
  listConventions,
  listNotifications,
  markNotificationRead,
} from "../../services.responsable";

const notificationRouteMap = {
  CONVENTION: "/responsable/conventions/{refId}",
  SUPERVISION: "/responsable/encadrement",
  REMINDER: "/responsable",
};

const notificationService = {
  listNotifications,
  markNotificationRead,
};

export default function ResponsableLayout() {
  const [counts, setCounts] = useState({
    toSign: 0,
    withoutSupervisor: getWithoutSupervisorCount(),
  });
  const [error, setError] = useState(null);

  useEffect(() => {
    let active = true;
    const reload = async () => {
      setError(null);
      try {
        const [all, withoutSupervisor] = await Promise.all([
          fetchAllResponsibleConventions(listConventions),
          // NEEDS BACKEND: this supervision-dependent list intentionally stays on the mock path.
          fetchAllResponsibleConventions(listConventions, { withoutSupervisor: true }),
        ]);
        if (!active) return;
        const conventionCounts = getResponsibleConventionCounts(all);
        setCounts({
          toSign: conventionCounts.toSign,
          withoutSupervisor: getWithoutSupervisorCount(withoutSupervisor),
        });
      } catch (loadError) {
        if (active) {
          setError({
            ...loadError,
            message: mapConventionError(loadError).message,
          });
        }
      }
    };
    void reload();
    const onChange = () => {
      void reload();
    };
    window.addEventListener(RESPONSABLE_DATA_CHANGED_EVENT, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      active = false;
      window.removeEventListener(RESPONSABLE_DATA_CHANGED_EVENT, onChange);
      window.removeEventListener("storage", onChange);
    };
  }, []);

  const navItems = [
    { to: "/responsable", label: "Accueil", icon: LayoutDashboard, end: true },
    {
      to: "/responsable/conventions",
      label: "Conventions",
      icon: FileSignature,
      badge: counts.toSign,
    },
    {
      to: "/responsable/encadrement",
      label: "Encadrement",
      icon: UsersRound,
      badge: counts.withoutSupervisor,
    },
    { to: "/responsable/modele", label: "Modèle de convention", icon: FileCheck2 },
    { to: "/responsable/echeance", label: "Échéance du PFE", icon: CalendarDays },
    { to: "/responsable/notifications", label: "Notifications", icon: Bell, badge: "unread" },
    { to: "/responsable/profil", label: "Mon profil", icon: UserRound },
  ];

  return (
    <AppShell
      roleLabel="Responsable"
      navItems={navItems}
      profilePath="/responsable/profil"
      notificationRouteMap={notificationRouteMap}
      notificationService={notificationService}
      errorBanner={error ? {
        title: "Impossible de mettre à jour les compteurs des conventions",
        message: error.message || "Une erreur est survenue.",
        onRetry: () => {
          window.dispatchEvent(new Event(RESPONSABLE_DATA_CHANGED_EVENT));
        },
      } : null}
    />
  );
}
