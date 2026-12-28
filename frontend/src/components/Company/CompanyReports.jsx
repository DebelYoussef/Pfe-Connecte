import { Info } from "lucide-react";
import PageHeader from "../ui/PageHeader";

// NEEDS BACKEND (reports)
export default function CompanyReports() {
  return (
    <section className="company-reports-page flex flex-col gap-6">
      <PageHeader
        eyebrow="Espace entreprise"
        title="Rapports"
        subtitle="Consultez les rapports de vos stagiaires lorsque le service sera disponible."
      />
      <div className="company-info-note" role="status">
        <Info size={16} aria-hidden="true" />
        <span>Le service des rapports n'est pas encore disponible.</span>
      </div>
    </section>
  );
}
