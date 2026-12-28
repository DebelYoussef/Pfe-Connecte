import useInternshipStatus from "../../hooks/useInternshipStatus";
import LockedPage from "../../components/LockedPage";
import ErrorBanner from "../../components/ErrorBanner";
import PageHeader from "../../components/ui/PageHeader";
import Skeleton from "../../components/ui/Skeleton";

// NEEDS BACKEND (reports)
const REPORTS_UNAVAILABLE = "Le service des rapports n'est pas encore disponible.";

export default function Report() {
  const { status, loading, error, supervision, refresh } =
    useInternshipStatus();
  const hasSupervisor = ["ACCEPTED", "ASSIGNED"].includes(
    supervision?.status,
  );

  if (loading)
    return (
      <section className="student-page" aria-busy="true">
        <Skeleton />
        <Skeleton />
      </section>
    );

  if (status !== "approved" && !error)
    return (
      <>
        <LockedPage
          eyebrow="Livrable final"
          title="Rapport de stage"
          requirements={[
            { label: "Convention créée", done: status !== "none" },
            { label: "Convention signée et approuvée", done: false },
          ]}
          ctaLabel="Voir ma convention"
          ctaTo="/student/convention"
        />
        <ErrorBanner
          title="Service indisponible"
          message={REPORTS_UNAVAILABLE}
        />
      </>
    );

  return (
    <section className="student-page">
      <PageHeader
        eyebrow="Livrable final"
        title="Rapport de stage"
        subtitle="Suivez les informations relatives à votre rapport de stage."
      />
      {error && (
        <ErrorBanner
          title="Impossible de vérifier le suivi du stage"
          message={error.message || "Veuillez réessayer."}
          onRetry={() => refresh()}
        />
      )}
      {!hasSupervisor && status === "approved" && (
        <p role="status" className="text-sm text-[var(--muted)]">
          Un encadrant accepté ou affecté est nécessaire pour accéder au dépôt du rapport.
        </p>
      )}
      <ErrorBanner
        title="Service indisponible"
        message={REPORTS_UNAVAILABLE}
      />
    </section>
  );
}
