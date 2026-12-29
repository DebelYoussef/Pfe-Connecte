import { useCallback, useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import ErrorBanner from "../../components/ErrorBanner";
import EmptyState from "../../components/ui/EmptyState";
import ReportReviewDialog from "../../components/reports/ReportReviewDialog";
import ReportVersionCard from "../../components/reports/ReportVersionCard";
import Skeleton from "../../components/ui/Skeleton";
import StatusBadge from "../../components/ui/StatusBadge";
import {
  listMySupervisions,
} from "../../services.teacher";
import {
  getJournalErrorMessage,
  listAllStudentJournals,
} from "../../services.journals";
import {
  getReportErrorMessage,
  getReportPdfUrl,
  listAllReports,
  reviewReport,
} from "../../services.reports";
import { buttonVariants } from "../student/parts/ui";
import { formatWeekRange, weekNumber } from "../student/parts/weeks";
import "./teacherStudentDetail.css";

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

function journalStatus(entry) {
  if (entry.state === "CHANGES_REQUESTED") return { code: "CHANGES_REQUESTED", label: "Modification demandée" };
  if (entry.state === "VALIDATED" || entry.validated) return { code: "VALIDATED", label: "Validée" };
  return { code: "SUBMITTED", label: "Soumise" };
}

export default function TeacherStudentDetail() {
  const { studentId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = searchParams.get("tab") === "report" ? "report" : "journal";
  const [data, setData] = useState({
    loading: true,
    error: null,
    forbidden: false,
    student: null,
    journals: [],
  });
  const [reportState, setReportState] = useState({
    loading: false,
    error: null,
    report: null,
    pending: false,
  });
  const [reviewTarget, setReviewTarget] = useState(null);
  const [comment, setComment] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);
  const [actionError, setActionError] = useState(null);
  const [downloading, setDownloading] = useState(false);

  const fetchData = useCallback(async () => {
    const { items: supervisions } = await listMySupervisions();
    const student = supervisions.find(
      (item) =>
        item.studentId === studentId &&
        ["ACCEPTED", "ASSIGNED"].includes(item.status),
    );
    if (!student) {
      return {
        loading: false,
        error: "Ce dossier n’est pas accessible à votre compte.",
        forbidden: true,
        student: null,
        journals: [],
      };
    }
    const journals = await listAllStudentJournals(studentId);
    return {
      loading: false,
      error: null,
      forbidden: false,
      student,
      journals,
    };
  }, [studentId]);

  const loadReport = useCallback(async () => {
    setReportState((current) => ({ ...current, loading: true, error: null }));
    try {
      const [latestReports, pendingReports] = await Promise.all([
        listAllReports({ scope: "all" }),
        listAllReports({ scope: "pending" }),
      ]);
      const report =
        latestReports.find((item) => item.studentId === studentId) || null;
      const pending = pendingReports.some(
        (item) => item.studentId === studentId && !item.teacherDecision,
      );
      setReportState({ loading: false, error: null, report, pending });
      return { report, pending };
    } catch (error) {
      setReportState((current) => ({
        ...current,
        loading: false,
        error,
      }));
      throw error;
    }
  }, [studentId]);

  const load = useCallback(async () => {
    setData((current) => ({ ...current, loading: true, error: null }));
    try {
      setData(await fetchData());
    } catch (error) {
      setData({
        loading: false,
        error: getJournalErrorMessage(error),
        forbidden: error?.status === 403,
        student: null,
        journals: [],
      });
    }
  }, [fetchData]);

  useEffect(() => {
    let active = true;
    fetchData()
      .then((result) => {
        if (active) setData(result);
      })
      .catch((error) => {
        if (active)
          setData({
            loading: false,
            error: getJournalErrorMessage(error),
            forbidden: error?.status === 403,
            student: null,
            journals: [],
          });
      });
    return () => {
      active = false;
    };
  }, [fetchData]);

  useEffect(() => {
    if (activeTab !== "report" || !data.student) return;
    loadReport().catch(() => {});
  }, [activeTab, data.student, loadReport]);

  async function downloadReport(report) {
    setDownloading(true);
    const popup = window.open("about:blank", "_blank");
    if (popup) popup.opener = null;
    try {
      const { url } = await getReportPdfUrl(report.studentId, report.version);
      if (popup) popup.location.href = url;
      else window.open(url, "_blank", "noopener,noreferrer");
    } catch (error) {
      popup?.close();
      setActionError(error);
    } finally {
      setDownloading(false);
    }
  }

  async function submitReview() {
    if (!reviewTarget) return;
    setReviewBusy(true);
    setActionError(null);
    try {
      await reviewReport(reviewTarget.studentId, reviewTarget.version, {
        decision: reviewTarget.decision,
        comment,
      });
      setReviewTarget(null);
      setComment("");
      await loadReport();
    } catch (error) {
      if (error?.status === 409) {
        try {
          await loadReport();
          setActionError({
            localMessage:
              "Ce rapport a déjà été traité ou remplacé. Les données ont été actualisées.",
          });
        } catch (refreshError) {
          setActionError(refreshError);
        }
      } else {
        setActionError(error);
      }
      setReviewTarget(null);
      setComment("");
    } finally {
      setReviewBusy(false);
    }
  }

  return (
    <section className="teacher-student-detail student-page">
      {data.loading ? (
        <div className="teacher-detail-loading" aria-label="Chargement">
          <Skeleton />
          <Skeleton />
          <Skeleton />
        </div>
      ) : data.error ? (
        <section className="teacher-detail-error" role="alert">
          <Link to="/teacher/etudiants">
            <ArrowLeft size={16} />
            Retour aux étudiants
          </Link>
          <h1>{data.forbidden ? "Dossier non accessible" : "Erreur de chargement"}</h1>
          <p>{data.error}</p>
          {!data.forbidden && (
            <button type="button" onClick={load}>
              Réessayer
            </button>
          )}
        </section>
      ) : (
        <>
          <header className="teacher-detail-header">
            <Link to="/teacher/etudiants" className="teacher-detail-back">
              <ArrowLeft size={16} />
              Retour
            </Link>
            <p className="teacher-detail-eyebrow">DOSSIER ÉTUDIANT</p>
            <h1>{data.student.studentName}</h1>
            <p className="teacher-detail-specialty">
              {data.student.specialty}
            </p>
            <div className="teacher-detail-meta">
              <span>
                <small>Établissement</small>
                <strong>{data.student.etab}</strong>
              </span>
              <span>
                <small>Entreprise</small>
                <strong>{data.student.companyName}</strong>
              </span>
              <span>
                <small>Sujet PFE</small>
                <strong>{data.student.subjectTitle}</strong>
              </span>
            </div>
          </header>

          <div className="teacher-detail-tabs" role="tablist" aria-label="Dossier étudiant">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "journal"}
              className={activeTab === "journal" ? "active" : ""}
              onClick={() => {
                setSearchParams({}, { replace: true });
              }}
            >
              Journal
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "report"}
              className={activeTab === "report" ? "active" : ""}
              onClick={() => {
                setSearchParams({ tab: "report" }, { replace: true });
              }}
            >
              Rapport
            </button>
          </div>

          {activeTab === "journal" ? (
            <section
              className="teacher-detail-panel"
              role="tabpanel"
              aria-label="Journal"
            >
              {data.journals.length ? (
                <div className="teacher-journal-list">
                  {data.journals.map((entry) => {
                    const state = journalStatus(entry);
                    return (
                      <article
                        className="teacher-detail-card"
                        key={entry.week}
                      >
                        <header>
                          <div>
                            <h3>Semaine {weekNumber(entry.week)}</h3>
                            <p>{formatWeekRange(entry.week)}</p>
                          </div>
                          <StatusBadge status={state.code} label={state.label} />
                        </header>
                        <p className="teacher-journal-content">
                          {entry.content}
                        </p>
                        <p className="teacher-journal-submitted">
                          Soumise le {formatDate(entry.submittedAt)}
                          {entry.validated && entry.validatedAt
                            ? ` · Validée le ${formatDate(entry.validatedAt)}`
                            : ""}
                        </p>
                        {entry.comment && (
                          <div className="teacher-journal-comment">
                            <span>Commentaire de l’entreprise</span>
                            <blockquote>{entry.comment}</blockquote>
                          </div>
                        )}
                        {entry.changeRequest?.comment && (
                          <div className="teacher-journal-comment">
                            <span>Modification demandée par l’entreprise</span>
                            <blockquote>{entry.changeRequest.comment}</blockquote>
                          </div>
                        )}
                        {entry.changeHistory?.map((change, index) => (
                          <div
                            className="teacher-journal-comment"
                            key={`${change.requestedAt}-${index}`}
                          >
                            <span>Modification précédente</span>
                            <blockquote>
                              {change.comment}
                              {change.resolvedAt
                                ? ` · Corrigée le ${formatDate(change.resolvedAt)}`
                                : ""}
                            </blockquote>
                          </div>
                        ))}
                      </article>
                    );
                  })}
                </div>
              ) : (
                <EmptyState
                  title="Aucune entrée de journal"
                  message="Les entrées hebdomadaires de cet étudiant apparaîtront ici."
                />
              )}
            </section>
          ) : (
            <section
              className="teacher-detail-panel"
              role="tabpanel"
              aria-label="Rapport"
            >
              {reportState.error && (
                <ErrorBanner
                  title="Impossible de charger le rapport"
                  message={getReportErrorMessage(reportState.error)}
                  onRetry={() => loadReport().catch(() => {})}
                />
              )}
              {actionError && (
                <ErrorBanner
                  title="Action impossible"
                  message={
                    actionError.localMessage || getReportErrorMessage(actionError)
                  }
                  onClose={() => setActionError(null)}
                />
              )}
              {reportState.loading ? (
                <div className="teacher-detail-loading" aria-busy="true">
                  <Skeleton />
                </div>
              ) : reportState.report ? (
                <ReportVersionCard
                  report={reportState.report}
                  downloading={downloading}
                  onDownload={() => void downloadReport(reportState.report)}
                  actions={
                    reportState.pending && !reportState.report.teacherDecision ? (
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          className={buttonVariants.secondary}
                          onClick={() => {
                            setComment("");
                            setReviewTarget({
                              ...reportState.report,
                              decision: "CHANGES_REQUESTED",
                            });
                          }}
                        >
                          Demander des modifications
                        </button>
                        <button
                          type="button"
                          className={buttonVariants.primary}
                          onClick={() => {
                            setComment("");
                            setReviewTarget({
                              ...reportState.report,
                              decision: "APPROVED",
                            });
                          }}
                        >
                          Approuver
                        </button>
                      </div>
                    ) : null
                  }
                />
              ) : (
                <EmptyState
                  title="Aucun rapport soumis"
                  message="Le rapport de cet étudiant apparaîtra ici après son dépôt."
                />
              )}
            </section>
          )}
        </>
      )}
      <ReportReviewDialog
        open={Boolean(reviewTarget)}
        decision={reviewTarget?.decision}
        comment={comment}
        onCommentChange={setComment}
        busy={reviewBusy}
        onCancel={() => {
          setReviewTarget(null);
          setComment("");
        }}
        onConfirm={() => void submitReview()}
      />

    </section>
  );
}
