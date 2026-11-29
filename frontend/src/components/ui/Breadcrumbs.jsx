import { ChevronRight } from "lucide-react";
import { Link, useLocation } from "react-router-dom";

const LABELS = {
  admin: "Administration",
  comptes: "Comptes",
  etablissements: "Établissements",
  company: "Entreprise",
  nouvelle: "Nouvelle offre",
  modifier: "Modifier",
  candidatures: "Candidatures",
  conventions: "Conventions",
  journaux: "Journaux",
  rapports: "Rapports",
  notifications: "Notifications",
  profil: "Profil",
  student: "Étudiant",
  convention: "Convention",
  encadrant: "Encadrant",
  journal: "Journal",
  rapport: "Rapport",
  offres: "Offres",
  teacher: "Enseignant",
  enseignants: "Enseignants",
  etudiants: "Étudiants",
  demandes: "Demandes d’encadrement",
  responsable: "Responsable",
  modele: "Modèle de convention",
  echeance: "Échéance du PFE",
};

const DETAIL_LABELS = {
  offres: "Détail de l’offre",
  conventions: "Détail de la convention",
  journaux: "Journal du stagiaire",
  rapports: "Détail du rapport",
  etudiants: "Dossier étudiant",
  etablissements: "Détail de l’établissement",
  candidatures: "Détail de la candidature",
};

export default function Breadcrumbs() {
  const { pathname } = useLocation();
  const segments = pathname.split("/").filter(Boolean);
  if (!segments.length) return null;

  const items = segments.map((segment, index) => {
    const to = `/${segments.slice(0, index + 1).join("/")}`;
    const previous = segments[index - 1];
    const hasDynamicSegment = index > 0 && !LABELS[segment] && !/^(?:admin|company|student|teacher|responsable)$/.test(segment);
    const label = hasDynamicSegment
      ? (DETAIL_LABELS[previous] || LABELS[previous] || "Détail")
      : (LABELS[segment] || decodeURIComponent(segment).replaceAll("-", " "));
    return { to, label };
  });

  return (
    <nav className="breadcrumbs" aria-label="Fil d’Ariane">
      {items.map((item, index) => (
        <span className="breadcrumbs-item" key={item.to}>
          {index > 0 && <ChevronRight className="breadcrumbs-separator" size={14} aria-hidden="true" />}
          {index === items.length - 1 ? (
            <span aria-current="page">{item.label}</span>
          ) : (
            <Link to={item.to}>{item.label}</Link>
          )}
        </span>
      ))}
    </nav>
  );
}
