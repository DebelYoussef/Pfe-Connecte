import {
  ArrowRight,
  BookOpenCheck,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  FileCheck2,
  FileSignature,
  GraduationCap,
  Search,
  ShieldCheck,
  UserRoundCheck,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import ThemeToggle from "../../components/ThemeToggle";
import "./landing.css";

const journey = [
  { label: "Offre", description: "Repérez un sujet de stage.", icon: Search },
  {
    label: "Candidature",
    description: "Postulez et suivez la réponse.",
    icon: BriefcaseBusiness,
  },
  {
    label: "Convention",
    description: "Complétez et signez le document.",
    icon: FileSignature,
  },
  {
    label: "Encadrement",
    description: "Associez un enseignant au stage.",
    icon: UserRoundCheck,
  },
  {
    label: "Journal",
    description: "Consignez le travail chaque semaine.",
    icon: BookOpenCheck,
  },
  {
    label: "Rapport",
    description: "Déposez le rapport pour validation.",
    icon: FileCheck2,
  },
];

const roles = [
  {
    title: "Étudiant",
    icon: GraduationCap,
    description:
      "Repère des offres, suit ses candidatures, complète sa convention, choisit un encadrant et dépose son journal et son rapport.",
  },
  {
    title: "Entreprise",
    icon: BriefcaseBusiness,
    description:
      "Publie des offres, examine les candidatures, signe les conventions et suit les journaux et rapports de ses stagiaires.",
  },
  {
    title: "Enseignant",
    icon: BookOpenCheck,
    description:
      "Répond aux demandes d’encadrement, suit ses étudiants et examine leurs rapports de PFE.",
  },
  {
    title: "Établissement",
    icon: Building2,
    description:
      "Vérifie et approuve les conventions, puis affecte un encadrant aux étudiants qui en ont besoin.",
  },
];

const qrCells = [
  1, 1, 1, 0, 1, 1, 1,
  1, 0, 1, 0, 1, 0, 1,
  1, 1, 1, 0, 1, 1, 1,
  0, 0, 0, 1, 0, 1, 0,
  1, 1, 0, 1, 1, 0, 1,
  1, 0, 1, 0, 0, 1, 0,
  1, 1, 1, 1, 0, 1, 1,
];

const signatures = [
  {
    label: "Étudiant",
    path: "M4 24c6-16 8-14 10-3 1 7 5-18 9-17 4 1-3 20 2 19 3-1 6-10 10-11",
  },
  {
    label: "Entreprise",
    path: "M4 21c5-12 8-11 10 2 2 9 4-20 9-19 4 1-1 20 4 18 3-1 5-8 9-10",
  },
  {
    label: "Établissement",
    path: "M4 22c7-14 8-13 11-2 2 8 4-17 9-17 4 0 0 18 4 18 3 0 6-9 9-10",
  },
];

function ConventionExample() {
  return (
    <div className="landing-stage" aria-label="Exemple illustratif de convention">
      <span className="landing-example-label">Exemple</span>
      <article className="landing-document">
        <div className="landing-document-topline">
          <span className="landing-document-monogram">PFE</span>
          <span>PFE Connect · Convention de stage</span>
        </div>
        <h3 className="landing-document-title">Convention de stage</h3>
        <p className="landing-document-copy">
          Un document partagé entre l’étudiant, l’entreprise et l’établissement.
        </p>

        <div className="landing-signatures" aria-label="Trois espaces de signature">
          {signatures.map(({ label, path }) => (
            <div className="landing-signature" key={label}>
              <svg viewBox="0 0 40 30" aria-hidden="true">
                <path d={path} />
              </svg>
              <span>{label}</span>
            </div>
          ))}
        </div>

        <div className="landing-document-footer">
          <div className="landing-qr-wrap">
            <span className="landing-qr" aria-hidden="true">
              {qrCells.map((filled, index) => (
                <i className={filled ? "landing-qr-cell-filled" : ""} key={index} />
              ))}
            </span>
            <span>Code QR de vérification</span>
          </div>
          <span className="landing-document-status">
            <ShieldCheck size={15} aria-hidden="true" />
            Vérifiable en ligne
          </span>
        </div>
      </article>

      <div className="landing-status-card landing-application-status">
        <span className="landing-status-icon">
          <BriefcaseBusiness size={17} aria-hidden="true" />
        </span>
        <span>
          <small>Étape du parcours</small>
          <strong>Candidature acceptée</strong>
        </span>
      </div>
      <div className="landing-status-card landing-journal-status">
        <span className="landing-status-icon">
          <BookOpenCheck size={17} aria-hidden="true" />
        </span>
        <span>
          <small>Suivi de stage</small>
          <strong>Journal validé</strong>
        </span>
      </div>
    </div>
  );
}

export default function Landing() {
  const [headerScrolled, setHeaderScrolled] = useState(false);

  useEffect(() => {
    document.title = "PFE Connect · Votre parcours de PFE";
  }, []);

  useEffect(() => {
    const updateHeader = () => {
      const next = window.scrollY > 0;
      setHeaderScrolled((current) => (current === next ? current : next));
    };
    updateHeader();
    window.addEventListener("scroll", updateHeader, { passive: true });
    return () => window.removeEventListener("scroll", updateHeader);
  }, []);

  return (
    <main className="landing">
      <header
        className={`landing-header${headerScrolled ? " landing-header-scrolled" : ""}`}
      >
        <div className="landing-shell landing-header-inner">
          <a className="landing-brand" href="/" aria-label="PFE Connect, accueil">
            <span className="landing-brand-monogram">PFE</span>
            <span>PFE Connect</span>
          </a>
          <nav className="landing-nav" aria-label="Navigation principale">
            <a href="#parcours">Parcours</a>
            <a href="#roles">Rôles</a>
            <a href="#verification">Vérification</a>
          </nav>
          <div className="landing-header-actions">
            <Link className="landing-button landing-button-quiet" to="/login">
              Se connecter
            </Link>
            <Link className="landing-button landing-button-primary" to="/signup">
              Créer un compte
            </Link>
            <span className="landing-theme-toggle">
              <ThemeToggle />
            </span>
          </div>
        </div>
      </header>

      <div className="landing-shell">
        <section className="landing-hero" aria-labelledby="landing-title">
          <div className="landing-hero-copy">
            <h1 id="landing-title">
              Votre PFE, de l’offre à la{" "}
              <span>convention vérifiée</span>
            </h1>
            <p className="landing-hero-description">
              Retrouvez au même endroit les étapes du stage, de la candidature
              jusqu’au suivi et à la validation des documents.
            </p>
            <div className="landing-hero-actions">
              <Link className="landing-button landing-button-primary" to="/signup">
                Créer un compte
                <ArrowRight size={17} aria-hidden="true" />
              </Link>
              <a className="landing-button landing-button-outline" href="#parcours">
                Découvrir le parcours
              </a>
            </div>
          </div>
          <ConventionExample />
        </section>

        <section
          className="landing-journey"
          id="parcours"
          aria-labelledby="landing-journey-title"
        >
          <div className="landing-section-intro">
            <h2 id="landing-journey-title">Du premier contact au rapport final</h2>
          </div>
          <ol className="landing-journey-list">
            {journey.map(({ label, description, icon: Icon }) => (
              <li className="landing-journey-step" key={label}>
                <span className="landing-journey-icon">
                  <Icon size={18} aria-hidden="true" />
                </span>
                <span className="landing-journey-copy">
                  <strong>{label}</strong>
                  <span>{description}</span>
                </span>
              </li>
            ))}
          </ol>
        </section>

        <section
          className="landing-roles"
          id="roles"
          aria-labelledby="landing-roles-title"
        >
          <div className="landing-section-intro">
            <h2 id="landing-roles-title">Les rôles dans le parcours</h2>
            <p>
              Chaque intervenant retrouve les actions liées à sa place dans le
              suivi du PFE.
            </p>
          </div>
          <div className="landing-role-list">
            {roles.map(({ title, icon: Icon, description }) => (
              <article className="landing-role-row" key={title}>
                <span className="landing-role-icon">
                  <Icon size={21} aria-hidden="true" />
                </span>
                <h3>{title}</h3>
                <p>{description}</p>
              </article>
            ))}
          </div>
        </section>

        <section
          className="landing-verification"
          id="verification"
          aria-labelledby="landing-verification-title"
        >
          <div className="landing-verification-mark">
            <ShieldCheck size={30} aria-hidden="true" />
          </div>
          <div className="landing-verification-copy">
            <h2 id="landing-verification-title">
              Une convention approuvée, vérifiable par QR
            </h2>
            <p>
              Le QR du document ouvre une page de vérification. Elle indique si
              la convention est approuvée, avec sa référence, sa date
              d’approbation et son établissement, sans afficher les données
              personnelles des signataires.
            </p>
          </div>
          <article className="landing-verified-example">
            <span className="landing-verified-example-label">Exemple</span>
            <div className="landing-verified-example-heading">
              <CheckCircle2 size={23} aria-hidden="true" />
              <h3>Convention vérifiée</h3>
            </div>
            <p>Le document correspond à une convention approuvée.</p>
            <div className="landing-verified-example-status">
              <span>Statut</span>
              <strong>Approuvée</strong>
            </div>
          </article>
        </section>

        <section className="landing-cta-band" aria-label="Créer un compte">
          <p>
            Prêt à suivre les étapes de votre projet de fin d’études au même
            endroit&nbsp;?
          </p>
          <div className="landing-cta-actions">
            <Link className="landing-button landing-button-primary" to="/signup">
              Créer un compte
              <ArrowRight size={17} aria-hidden="true" />
            </Link>
            <Link className="landing-button landing-button-outline" to="/login">
              Se connecter
            </Link>
          </div>
        </section>
      </div>

      <footer className="landing-footer">
        <div className="landing-shell landing-footer-inner">
          <a className="landing-brand" href="/" aria-label="PFE Connect, accueil">
            <span className="landing-brand-monogram">PFE</span>
            <span>PFE Connect</span>
          </a>
          <span>Projet académique</span>
        </div>
      </footer>
    </main>
  );
}
