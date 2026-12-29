import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarDays,
  Download,
  ExternalLink,
  FileText,
  MapPin,
} from "lucide-react";
import ErrorBanner, { getErrorBanner } from "../ErrorBanner";
import ConfirmDialog from "../ui/ConfirmDialog";
import PageHeader from "../ui/PageHeader";
import Skeleton from "../ui/Skeleton";
import StatusBadge from "../ui/StatusBadge";
import Toast from "../ui/Toast";
import useReferenceData from "../../hooks/useReferenceData";
import {
  actOnApplication,
  getCandidateCvUrl,
  getCandidateProfile,
  getOffer,
} from "../../services.company";
import { chip, formatBytes, tone } from "../../pages/student/parts/ui";

const PROFILE_LINKS = [
  { key: "linkedin", label: "LinkedIn" },
  { key: "github", label: "GitHub" },
  { key: "portfolio", label: "Portfolio" },
];

function initials(name = "") {
  return (
    name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0])
      .join("")
      .toLocaleUpperCase("fr") || "?"
  );
}

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : new Intl.DateTimeFormat("fr-FR", {
        day: "numeric",
        month: "long",
        year: "numeric",
      }).format(date);
}

function safeHttpsUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

function ActionErrorBanner({ error, onRetry, onClose }) {
  const banner = getErrorBanner(error);
  return (
    <ErrorBanner
      title={banner.title}
      message={banner.message}
      onRetry={onRetry}
      onClose={onClose}
    />
  );
}

export default function CompanyCandidateProfile() {
  const { offerId, studentId } = useParams();
  const [candidate, setCandidate] = useState(null);
  const [profileLoading, setProfileLoading] = useState(true);
  const [profileError, setProfileError] = useState(null);
  const [profileRetry, setProfileRetry] = useState(0);
  const [offer, setOffer] = useState(null);
  const [offerLoading, setOfferLoading] = useState(true);
  const [offerError, setOfferError] = useState(null);
  const [offerRetry, setOfferRetry] = useState(0);
  const [actionError, setActionError] = useState(null);
  const [cvError, setCvError] = useState(null);
  const [dialogAction, setDialogAction] = useState(null);
  const [busy, setBusy] = useState(false);
  const [openingCv, setOpeningCv] = useState(false);
  const [toast, setToast] = useState("");

  useEffect(() => {
    let active = true;
    setProfileLoading(true);
    setProfileError(null);
    setCandidate(null);
    getCandidateProfile(offerId, studentId)
      .then((result) => {
        if (active) setCandidate(result);
      })
      .catch((error) => {
        if (active) setProfileError(error);
      })
      .finally(() => {
        if (active) setProfileLoading(false);
      });
    return () => {
      active = false;
    };
  }, [offerId, studentId, profileRetry]);

  useEffect(() => {
    let active = true;
    const candidateId = candidate?.studentId;
    if (!candidateId) {
      setOfferLoading(false);
      setOfferError(null);
      setOffer(null);
      return () => {
        active = false;
      };
    }
    setOfferLoading(true);
    setOfferError(null);
    setOffer(null);
    getOffer(offerId)
      .then((result) => {
        if (active) setOffer(result);
      })
      .catch((error) => {
        if (active) setOfferError(error);
      })
      .finally(() => {
        if (active) setOfferLoading(false);
      });
    return () => {
      active = false;
    };
  }, [candidate?.studentId, offerId, offerRetry]);

  const references = useReferenceData({
    etab: candidate?.etab || "",
    department: candidate?.department || "",
    enabled: Boolean(candidate),
  });
  const requiredSkills = useMemo(
    () => new Set((offer?.skills || []).map((skill) => skill.toLocaleLowerCase("fr"))),
    [offer],
  );
  const fullName = candidate
    ? `${candidate.firstName} ${candidate.lastName}`.trim()
    : "";
  const institution =
    candidate?.institutionName ||
    references.institutions.find((item) => item.id === candidate?.etab)?.name;
  const department = references.departments.find(
    (item) => item.code === candidate?.department,
  );
  const specialty = references.specialties.find(
    (item) => item.code === candidate?.specialty,
  );
  const backToApplications = `/company/candidatures?offer=${encodeURIComponent(offerId)}`;

  useEffect(() => {
    document.title = fullName
      ? `${fullName} · Profil du candidat · PFE Connect`
      : "Profil du candidat · PFE Connect";
  }, [fullName]);

  function retryProfile() {
    setActionError(null);
    setProfileRetry((value) => value + 1);
  }

  async function openCandidateCv() {
    let downloadWindow = null;
    setCvError(null);
    setOpeningCv(true);
    try {
      downloadWindow = window.open("about:blank", "_blank");
      if (downloadWindow) downloadWindow.opener = null;
      const { url } = await getCandidateCvUrl(offerId, studentId);
      if (downloadWindow) downloadWindow.location.href = url;
      else window.open(url, "_blank", "noopener,noreferrer");
    } catch (error) {
      downloadWindow?.close();
      if (error?.status === 404) setToast("CV non disponible");
      else setCvError(error);
    } finally {
      setOpeningCv(false);
    }
  }

  async function runAction(action) {
    if (!candidate || busy) return;
    setBusy(true);
    setActionError(null);
    try {
      const updated = await actOnApplication(offerId, studentId, action);
      setCandidate((current) =>
        current
          ? {
              ...current,
              application: {
                ...current.application,
                status: updated.status,
              },
            }
          : current,
      );
      setDialogAction(null);
      setToast(
        action === "in_progress"
          ? "La candidature est passée en cours."
          : action === "accept"
            ? "La candidature a été acceptée."
            : "La candidature a été refusée.",
      );
    } catch (error) {
      setDialogAction(null);
      if (error?.status === 403 && error?.code === "PROFILE_ACCESS_ENDED") {
        setCandidate(null);
        setProfileError(error);
      } else {
        setActionError(error);
      }
    } finally {
      setBusy(false);
    }
  }

  const backLink = (
    <Link className="company-small-link" to={backToApplications}>
      <ArrowLeft size={15} aria-hidden="true" />
      Retour aux candidatures
    </Link>
  );

  const accessEnded =
    profileError?.status === 403 &&
    profileError?.code === "PROFILE_ACCESS_ENDED";
  const profileErrorBanner = profileError && getErrorBanner(profileError);

  return (
    <section className="company-applications-page">
      {backLink}
      <PageHeader
        eyebrow="Espace entreprise"
        title="Profil du candidat"
        subtitle={fullName || "Informations de la candidature"}
      />

      {profileLoading ? (
        <div className="flex flex-col gap-4" aria-busy="true">
          <Skeleton className="h-52 rounded" />
          <Skeleton className="h-40 rounded" />
        </div>
      ) : accessEnded ? (
        <div className="rounded border border-line bg-surface p-6">
          <p className="m-0 text-ink">
            Cette candidature est terminée : le profil n'est plus accessible.
          </p>
        </div>
      ) : profileError ? (
        <ErrorBanner
          title={
            profileError.status === 404
              ? "Candidature introuvable"
              : profileError.status === 403
                ? "Accès refusé"
                : profileErrorBanner.title
          }
          message={
            profileError.status === 404
              ? "Cette candidature est introuvable."
              : profileError.status === 403
                ? "Vous ne pouvez pas consulter cette candidature."
                : profileErrorBanner.message
          }
          onRetry={retryProfile}
        />
      ) : candidate ? (
        <>
          {offerError && (
            <ActionErrorBanner
              error={offerError}
              onRetry={() => setOfferRetry((value) => value + 1)}
              onClose={() => setOfferError(null)}
            />
          )}
          {references.error && (
            <ActionErrorBanner
              error={references.error}
              onRetry={references.retry}
            />
          )}
          {actionError && (
            <ActionErrorBanner
              error={actionError}
              onRetry={retryProfile}
              onClose={() => setActionError(null)}
            />
          )}
          {cvError && (
            <ActionErrorBanner
              error={cvError}
              onRetry={() => void openCandidateCv()}
              onClose={() => setCvError(null)}
            />
          )}

          <div className="grid gap-4 xl:grid-cols-[minmax(0,1.5fr)_minmax(280px,0.8fr)]">
            <div className="flex flex-col gap-4">
              <article className="company-applicant-card">
                <div className="company-applicant-heading">
                  <span className="company-applicant-avatar" aria-hidden="true">
                    {initials(fullName)}
                  </span>
                  <div className="company-applicant-name">
                    <h3>{fullName}</h3>
                    <p>
                      {institution || (
                        <span className="text-ink-soft">
                          {candidate.etab || "Établissement non renseigné"}
                        </span>
                      )}
                    </p>
                  </div>
                  <StatusBadge status={candidate.application.status} />
                </div>

                <div className="company-applicant-meta">
                  <span>
                    <CalendarDays size={14} aria-hidden="true" />
                    Candidature envoyée le {formatDate(candidate.application.createdAt)}
                  </span>
                  {candidate.gouvernorat && (
                    <span>
                      <MapPin size={14} aria-hidden="true" />
                      {candidate.gouvernorat}
                    </span>
                  )}
                </div>

                <dl className="mt-5 grid gap-4 border-t border-line pt-4 sm:grid-cols-2">
                  <div>
                    <dt className="text-xs font-semibold text-ink-soft">Établissement</dt>
                    <dd className="m-0 mt-1 text-sm text-ink">
                      {institution ? (
                        institution
                      ) : (
                        <span className="text-ink-soft">
                          {candidate.etab || "Non renseigné"}
                        </span>
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold text-ink-soft">Département</dt>
                    <dd className="m-0 mt-1 text-sm text-ink">
                      {department?.name || (
                        <span className="text-ink-soft">
                          {candidate.department || "Non renseigné"}
                        </span>
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold text-ink-soft">Spécialité</dt>
                    <dd className="m-0 mt-1 text-sm text-ink">
                      {specialty?.name || (
                        <span className="text-ink-soft">
                          {candidate.specialty || "Non renseignée"}
                        </span>
                      )}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs font-semibold text-ink-soft">Gouvernorat</dt>
                    <dd className="m-0 mt-1 text-sm text-ink">
                      {candidate.gouvernorat || "Non renseigné"}
                    </dd>
                  </div>
                </dl>

                <div className="company-applicant-skills">
                  <strong>Compétences</strong>
                  {candidate.skills.length ? (
                    <div>
                      {candidate.skills.map((skill) => {
                        const required = requiredSkills.has(
                          skill.toLocaleLowerCase("fr"),
                        );
                        return (
                          <span
                            key={skill}
                            className={`${chip} ${required ? tone.primary : tone.neutral} ${required ? "matched" : ""}`}
                          >
                            {skill}
                          </span>
                        );
                      })}
                    </div>
                  ) : (
                    <p>Aucune compétence renseignée.</p>
                  )}
                  {offerLoading && (
                    <p>Chargement des compétences requises de l’offre…</p>
                  )}
                </div>

                <div className="company-applicant-actions">
                  {candidate.application.status === "VIEWED" && (
                    <button
                      className="company-secondary-button"
                      type="button"
                      disabled={busy}
                      onClick={() => void runAction("in_progress")}
                    >
                      Passer en cours
                    </button>
                  )}
                  {["PENDING", "VIEWED", "IN_PROGRESS"].includes(
                    candidate.application.status,
                  ) && (
                    <>
                      <button
                        className="company-primary-button"
                        type="button"
                        disabled={busy}
                        onClick={() => setDialogAction("accept")}
                      >
                        Accepter
                      </button>
                      <button
                        className="company-danger-button"
                        type="button"
                        disabled={busy}
                        onClick={() => setDialogAction("reject")}
                      >
                        Refuser
                      </button>
                    </>
                  )}
                  {candidate.application.status === "ACCEPTED" && (
                    <>
                      <button
                        className="company-danger-button"
                        type="button"
                        disabled={busy}
                        onClick={() => setDialogAction("reject")}
                      >
                        Refuser
                      </button>
                      <span className="company-application-waiting">
                        En attente de la confirmation de l’étudiant
                      </span>
                    </>
                  )}
                </div>
              </article>

              <article className="company-applicant-card">
                <h3 className="m-0 text-base font-semibold text-ink">
                  Présentation
                </h3>
                <p className="m-0 mt-3 whitespace-pre-wrap text-sm leading-6 text-ink">
                  {candidate.bio || "Aucune présentation renseignée."}
                </p>
              </article>

              <article className="company-applicant-card">
                <h3 className="m-0 text-base font-semibold text-ink">Liens</h3>
                <div className="mt-3 flex flex-wrap gap-2">
                  {PROFILE_LINKS.filter((item) => candidate.links?.[item.key]).map(
                    (item) => {
                      const url = safeHttpsUrl(candidate.links[item.key]);
                      return url ? (
                        <a
                          key={item.key}
                          className="company-secondary-button"
                          href={url.href}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          <ExternalLink size={14} aria-hidden="true" />
                          {item.label}
                          <span className="text-xs text-ink-soft">{url.host}</span>
                        </a>
                      ) : null;
                    },
                  )}
                  {!PROFILE_LINKS.some((item) => candidate.links?.[item.key]) && (
                    <p className="m-0 text-sm text-ink-soft">
                      Aucun lien renseigné.
                    </p>
                  )}
                </div>
              </article>
            </div>

            <aside className="flex flex-col gap-4">
              <article className="company-applicant-card">
                <h3 className="m-0 text-base font-semibold text-ink">CV</h3>
                {candidate.cv ? (
                  <div className="mt-4 flex flex-col gap-3">
                    <div className="flex min-w-0 items-center gap-3">
                      <span className="grid size-10 shrink-0 place-items-center rounded border border-line bg-surface text-[var(--danger)]">
                        <FileText size={18} aria-hidden="true" />
                      </span>
                      <div className="min-w-0">
                        <strong className="block truncate text-sm text-ink">
                          {candidate.cv.fileName}
                        </strong>
                        <span className="text-xs text-ink-soft">
                          {formatBytes(candidate.cv.size)} · déposé le{" "}
                          {formatDate(candidate.cv.uploadedAt)}
                        </span>
                      </div>
                    </div>
                    <button
                      className="company-secondary-button self-start"
                      type="button"
                      disabled={openingCv}
                      onClick={() => void openCandidateCv()}
                    >
                      <Download size={15} aria-hidden="true" />
                      Télécharger
                    </button>
                  </div>
                ) : (
                  <p className="m-0 mt-3 text-sm text-ink-soft">
                    Aucun CV déposé.
                  </p>
                )}
              </article>
            </aside>
          </div>
        </>
      ) : null}

      {dialogAction && (
        <ConfirmDialog
          open
          title={
            dialogAction === "accept"
              ? "Accepter cette candidature ?"
              : "Refuser cette candidature ?"
          }
          body={
            dialogAction === "accept"
              ? "L’étudiant devra confirmer cette proposition."
              : "L’étudiant sera notifié et libérera une de ses 5 candidatures."
          }
          confirmLabel={
            busy
              ? "Mise à jour…"
              : dialogAction === "accept"
                ? "Accepter"
                : "Refuser"
          }
          confirmDisabled={busy}
          confirmTooltip={busy ? "Une action est en cours." : undefined}
          onCancel={() => setDialogAction(null)}
          onConfirm={() => void runAction(dialogAction)}
        />
      )}
      {toast && <Toast message={toast} onClose={() => setToast("")} />}
    </section>
  );
}
