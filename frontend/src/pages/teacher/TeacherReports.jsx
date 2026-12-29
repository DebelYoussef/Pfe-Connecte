import { useCallback, useEffect, useState } from "react";
import PageHeader from "../../components/ui/PageHeader";
import EmptyState from "../../components/ui/EmptyState";
import ErrorBanner from "../../components/ErrorBanner";
import ReportReviewDialog from "../../components/reports/ReportReviewDialog";
import ReportVersionCard from "../../components/reports/ReportVersionCard";
import Skeleton from "../../components/ui/Skeleton";
import {
  getReportErrorMessage,
  getReportPdfUrl,
  listAllReports,
  REPORTS_CHANGED_EVENT,
  reviewReport,
} from "../../services.reports";
import { buttonVariants } from "../student/parts/ui";

export default function TeacherReports() {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [reviewTarget, setReviewTarget] = useState(null);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [latest, pending] = await Promise.all([
        listAllReports({ scope: "all" }),
        listAllReports({ scope: "pending" }),
      ]);
      const pendingVersions = new Set(
        pending.map((report) => `${report.studentId}-${report.version}`),
      );
      setItems(
        latest.map((report) => ({
          ...report,
          pendingForReviewer: pendingVersions.has(
            `${report.studentId}-${report.version}`,
          ),
        })),
      );
    } catch (loadError) {
      setError(loadError);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    window.addEventListener(REPORTS_CHANGED_EVENT, load);
    return () => window.removeEventListener(REPORTS_CHANGED_EVENT, load);
  }, [load]);

  async function download(report) {
    setDownloading(report.version);
    const popup = window.open("about:blank", "_blank");
    if (popup) popup.opener = null;
    try {
      const { url } = await getReportPdfUrl(report.studentId, report.version);
      if (popup) popup.location.href = url;
      else window.open(url, "_blank", "noopener,noreferrer");
    } catch (downloadError) {
      popup?.close();
      setActionError(downloadError);
    } finally {
      setDownloading(null);
    }
  }

  async function submitReview() {
    if (!reviewTarget) return;
    setBusy(true);
    setActionError(null);
    try {
      await reviewReport(reviewTarget.studentId, reviewTarget.version, {
        decision: reviewTarget.decision,
        comment,
      });
      setReviewTarget(null);
      setComment("");
      await load();
    } catch (reviewError) {
      if (reviewError?.status === 409) {
        await load();
        setActionError({
          localMessage:
            "Ce rapport a déjà été traité ou remplacé. La liste a été actualisée.",
        });
      } else {
        setActionError(reviewError);
      }
      setReviewTarget(null);
      setComment("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="student-page flex flex-col gap-5">
      <PageHeader
        eyebrow="Espace enseignant"
        title="Rapports PFE"
        subtitle="Examinez les rapports qui attendent votre décision."
      />
      {error && (
        <ErrorBanner
          title="Impossible de charger les rapports"
          message={getReportErrorMessage(error)}
          onRetry={() => void load()}
        />
      )}
      {actionError && (
        <ErrorBanner
          title="Action impossible"
          message={actionError.localMessage || getReportErrorMessage(actionError)}
          onClose={() => setActionError(null)}
        />
      )}
      {loading ? (
        <div className="grid gap-3" aria-busy="true">
          <Skeleton className="h-40 rounded" />
          <Skeleton className="h-40 rounded" />
        </div>
      ) : items.length ? (
        <div className="flex flex-col gap-4">
          {items.map((report) => (
            <article
              key={`${report.studentId}-${report.version}`}
              className="rounded-[4px] border border-[var(--border)] bg-[var(--surface)] p-4"
            >
              {report.studentName && (
                <p className="mb-3 text-sm font-semibold text-[var(--text)]">
                  Étudiant : {report.studentName}
                </p>
              )}
              {report.companyName && (
                <p className="mb-3 text-sm text-[var(--muted)]">
                  Entreprise : {report.companyName}
                </p>
              )}
              <ReportVersionCard
                report={report}
                downloading={downloading === report.version}
                onDownload={() => void download(report)}
                showRule={false}
                actions={
                  report.pendingForReviewer && !report.teacherDecision ? (
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        className={buttonVariants.secondary}
                        onClick={() => {
                          setComment("");
                          setReviewTarget({
                            ...report,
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
                            ...report,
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
            </article>
          ))}
        </div>
      ) : (
        <EmptyState
          title="Aucun rapport soumis"
          message="Les dernières versions des rapports de vos étudiants apparaîtront ici."
        />
      )}
      <ReportReviewDialog
        open={Boolean(reviewTarget)}
        decision={reviewTarget?.decision}
        comment={comment}
        onCommentChange={setComment}
        busy={busy}
        onCancel={() => {
          setReviewTarget(null);
          setComment("");
        }}
        onConfirm={() => void submitReview()}
      />
    </section>
  );
}
