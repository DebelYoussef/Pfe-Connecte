import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Check, MessageSquareText } from "lucide-react";
import { CompanyAvatar } from "./CompanyVisuals";
import ErrorBanner from "../ErrorBanner";
import ConfirmDialog from "../ui/ConfirmDialog";
import EmptyState from "../ui/EmptyState";
import Skeleton from "../ui/Skeleton";
import StatusBadge from "../ui/StatusBadge";
import Toast from "../ui/Toast";
import { getConventionDateRange } from "../../lib/conventionPeriod";
import {
  COMPANY_DATA_CHANGED_EVENT,
  getCompanyInternJournalData,
  validateJournalEntry,
  requestJournalChanges,
} from "../../services.company";
import { getJournalErrorMessage } from "../../services.journals";
import {
  formatWeekRange,
  isoWeek,
  weeksBetween,
} from "../../pages/student/parts/weeks";

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("fr-FR", {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

function weekStatus(week, entry, currentWeek) {
  if (entry?.state === "CHANGES_REQUESTED") return { code: "CHANGES_REQUESTED", label: "Modification demandée" };
  if (entry?.state === "VALIDATED" || entry?.validated) return { code: "VALIDATED", label: "Validée" };
  if (entry) return { code: "SUBMITTED", label: "Soumise" };
  if (week < currentWeek) return { code: "PENDING", label: "En retard" };
  return { code: "DRAFT", label: "À rédiger" };
}

export default function CompanyJournalDetail() {
  const { studentId } = useParams();
  const [intern, setIntern] = useState(null);
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [actionError, setActionError] = useState("");
  const [selectedEntry, setSelectedEntry] = useState(null);
  const [dialogAction, setDialogAction] = useState("VALIDATE");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const found = await getCompanyInternJournalData(studentId);
      setIntern(found);
      setEntries(found.journals);
    } catch (error) {
      setLoadError(error);
      setIntern(null);
      setEntries([]);
    } finally {
      setLoading(false);
    }
  }, [studentId]);

  useEffect(() => {
    let active = true;
    const refresh = () => {
      if (active) void load();
    };
    Promise.resolve().then(refresh);
    window.addEventListener(COMPANY_DATA_CHANGED_EVENT, refresh);
    return () => {
      active = false;
      window.removeEventListener(COMPANY_DATA_CHANGED_EVENT, refresh);
    };
  }, [load]);

  const entryByWeek = useMemo(
    () => new Map(entries.map((entry) => [entry.week, entry])),
    [entries],
  );
  const currentWeek = isoWeek(new Date());
  const conventionPeriod = useMemo(
    () => getConventionDateRange(intern?.periodValues),
    [intern],
  );
  const expectedWeeks = useMemo(
    () =>
      [
        ...new Set([
          ...(conventionPeriod
            ? weeksBetween(
                conventionPeriod.startDate,
                conventionPeriod.endDate,
              )
            : [currentWeek]),
          ...entries.map((item) => item.week),
        ]),
      ]
        .sort((a, b) => b.localeCompare(a)),
    [conventionPeriod, currentWeek, entries],
  );
  const studentName = intern?.studentName || intern?.studentId || "";
  const internContext = [intern?.offerTitle, intern?.etab]
    .filter(Boolean)
    .join(" · ");

  async function submitValidation() {
    if (!selectedEntry) return;
    setBusy(true);
    setActionError("");
    try {
      await validateJournalEntry(
        studentId,
        selectedEntry.week,
        comment,
      );
      setSelectedEntry(null);
      setComment("");
      await load();
      setToast("L’entrée de journal a été validée.");
    } catch (error) {
      if (error?.status === 409) {
        setSelectedEntry(null);
        setComment("");
        await load();
      }
      setActionError(getJournalErrorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function submitChangeRequest() {
    if (!selectedEntry) return;
    const value = comment.trim();
    if (!value) return;
    setBusy(true);
    setActionError("");
    try {
      await requestJournalChanges(studentId, selectedEntry.week, value);
      setSelectedEntry(null);
      setComment("");
      await load();
      setToast("La modification a été demandée.");
    } catch (error) {
      if (error?.status === 409) {
        setSelectedEntry(null);
        setComment("");
        await load();
      }
      setActionError(getJournalErrorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  const closeDialog = () => {
    setSelectedEntry(null);
    setDialogAction("VALIDATE");
    setComment("");
  };

  return (
    <section className="company-journal-detail flex flex-col gap-6">
      <Link
        to="/company/journaux"
        className="inline-flex w-fit items-center gap-2 text-sm font-medium text-primary hover:underline"
      >
        <ArrowLeft className="size-4" aria-hidden="true" />
        Retour aux journaux
      </Link>

      {actionError && (
        <ErrorBanner
          title="Action impossible"
          message={actionError}
          onRetry={() => void load()}
          onClose={() => setActionError("")}
        />
      )}

      {loadError && (
        <ErrorBanner
          title={
            loadError.status === 403
              ? "Accès refusé (403)"
              : loadError.status === 404
                ? "Stagiaire introuvable (404)"
                : "Impossible de charger le journal"
          }
          message={getJournalErrorMessage(loadError)}
          onRetry={() => void load()}
        />
      )}

      {loading ? (
        <div className="grid gap-3" aria-label="Chargement">
          <Skeleton className="h-28 rounded" />
          <Skeleton className="h-36 rounded" />
          <Skeleton className="h-36 rounded" />
        </div>
      ) : loadError ? null : intern ? (
        <>
          <header className="company-journal-detail-header">
            <CompanyAvatar name={studentName} />
            <div className="min-w-0">
              <p className="company-eyebrow">Journal de stage</p>
              <span className="company-person-name">{studentName}</span>
              {internContext && (
                <p className="company-intern-meta">{internContext}</p>
              )}
            </div>
          </header>

          {expectedWeeks.length ? (
            <ol className="company-week-list">
              {expectedWeeks.map((week) => {
                const entry = entryByWeek.get(week);
                const status = weekStatus(week, entry, currentWeek);
                return (
                  <li
                    key={week}
                    className="company-week-card"
                  >
                    <div className="company-week-header">
                      <div>
                        <h3 className="company-week-title">{formatWeekRange(week)}</h3>
                        {entry?.submittedAt && (
                          <p className="company-week-submitted">Soumise le {formatDate(entry.submittedAt)}</p>
                        )}
                      </div>
                      <span className="company-nowrap"><StatusBadge status={status.code} label={status.label} /></span>
                    </div>

                    {entry ? (
                      <div className="company-week-entry">
                        <div className="company-entry-content">
                          <p>{entry.content}</p>
                        </div>
                        {entry.validated && (
                          <blockquote className="company-entry-comment">
                            <p>
                              Validée le {formatDate(entry.validatedAt)}
                            </p>
                            {entry.comment && (
                              <p className="mt-2 italic">« {entry.comment} »</p>
                            )}
                          </blockquote>
                        )}
                        {entry.state === "CHANGES_REQUESTED" && entry.changeRequest && (
                          <blockquote className="company-entry-change-request">
                            <p className="company-entry-change-label">Modification demandée</p>
                            <p className="mt-2 italic">« {entry.changeRequest.comment} »</p>
                            <p className="mt-2 text-sm font-medium">En attente de l’étudiant</p>
                          </blockquote>
                        )}
                        {entry.changeHistory?.length > 0 && (
                          <div className="mt-3">
                            <p className="text-sm font-semibold">Modifications précédentes</p>
                            {entry.changeHistory.map((change, index) => (
                              <blockquote
                                className="company-entry-change-request"
                                key={`${change.requestedAt}-${index}`}
                              >
                                <p>« {change.comment} »</p>
                                {change.resolvedAt && (
                                  <p className="mt-2 text-sm">
                                    Corrigée le {formatDate(change.resolvedAt)}
                                  </p>
                                )}
                              </blockquote>
                            ))}
                          </div>
                        )}
                        {(entry.state || (entry.validated ? "VALIDATED" : "SUBMITTED")) === "SUBMITTED" && (
                          <div className="company-entry-actions">
                            <button
                              type="button"
                              onClick={() => {
                                setSelectedEntry(entry);
                                setDialogAction("VALIDATE");
                                setComment("");
                              }}
                              className="company-primary-button interactive"
                            >
                              <Check className="size-4" aria-hidden="true" />
                              Valider
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setSelectedEntry(entry);
                                setDialogAction("REQUEST");
                                setComment("");
                              }}
                              className="company-secondary-button interactive"
                            >
                              <MessageSquareText className="size-4" aria-hidden="true" />
                              Demander une modification
                            </button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <p className="mt-4 text-sm text-ink-soft">
                        {status.label === "En retard"
                          ? "Aucune entrée n’a été déposée pour cette semaine."
                          : "L’entrée de cette semaine n’a pas encore été déposée."}
                      </p>
                    )}
                  </li>
                );
              })}
            </ol>
          ) : (
            <EmptyState
              title="Aucune semaine à afficher"
              message="Les semaines de stage apparaîtront ici."
              actionLabel="Retour aux journaux"
              actionTo="/company/journaux"
            />
          )}
        </>
      ) : (
        <EmptyState
          title="Stagiaire introuvable"
          message="Ce stagiaire ne fait pas partie des stagiaires suivis par votre entreprise."
          actionLabel="Retour aux journaux"
          actionTo="/company/journaux"
        />
      )}

      <ConfirmDialog
        open={Boolean(selectedEntry)}
        title={dialogAction === "REQUEST" ? "Demander une modification ?" : "Valider cette entrée ?"}
        body={
          dialogAction === "REQUEST"
            ? "L’étudiant sera notifié et pourra modifier son entrée."
            : "Vous pouvez ajouter un commentaire facultatif avant de valider l’entrée."
        }
        confirmLabel={
          dialogAction === "REQUEST"
            ? busy ? "Envoi…" : "Demander une modification"
            : busy ? "Validation…" : "Valider l'entrée"
        }
        confirmDisabled={
          busy || (dialogAction === "REQUEST" && !comment.trim())
        }
        confirmTooltip={
          busy
            ? "Action en cours."
            : dialogAction === "REQUEST" && !comment.trim()
              ? "Ajoutez un commentaire pour demander une modification."
              : undefined
        }
        onCancel={closeDialog}
        onConfirm={() =>
          dialogAction === "REQUEST"
            ? void submitChangeRequest()
            : void submitValidation()
        }
      >
        <label className="mt-4 grid gap-2 text-sm font-medium text-ink">
          {dialogAction === "REQUEST" ? "Commentaire (obligatoire)" : "Commentaire (facultatif)"}
          <textarea
            value={comment}
            maxLength={1000}
            rows={4}
            onChange={(event) => setComment(event.target.value)}
            className="resize-y rounded border border-line bg-bg px-3 py-2 text-sm font-normal text-ink"
          />
          <span className="text-right text-xs font-normal text-ink-soft">
            {comment.length} / 1000
          </span>
        </label>
      </ConfirmDialog>
      {toast && <Toast message={toast} onClose={() => setToast("")} />}
    </section>
  );
}
