import PageHeader from "../../components/ui/PageHeader";

// NEEDS BACKEND (reports)
export default function TeacherReports() {
  return (
    <section className="student-page" aria-label="Rapports PFE">
      <PageHeader
        eyebrow="Espace enseignant"
        title="Rapports PFE"
        subtitle="Consultez les rapports de vos étudiants lorsque le service sera disponible."
      />
      <p className="text-sm text-[var(--muted)]" role="status">
        Le service des rapports n'est pas encore disponible.
      </p>
    </section>
  );
}
