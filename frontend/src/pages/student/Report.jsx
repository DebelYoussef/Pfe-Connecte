import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import ErrorBanner from "../../components/ErrorBanner";
import EmptyState from "../../components/ui/EmptyState";
import PageHeader from "../../components/ui/PageHeader";
import ReportVersionCard from "../../components/reports/ReportVersionCard";
import Skeleton from "../../components/ui/Skeleton";
import useInternshipStatus from "../../hooks/useInternshipStatus";
import {
  getReportErrorMessage,
  getReportPdfUrl,
  listAllMyReports,
  REPORTS_CHANGED_EVENT,
} from "../../services.reports";
import {
  createReportUploadUrl,
  uploadToPresignedPost,
} from "../../services";
import ActionButton from "./parts/ActionButton";
import FileDropzone from "./parts/FileDropzone";
import { buttonVariants } from "./parts/ui";

const MAX_BYTES = 20 * 1024 * 1024;
const POLL_EVERY = 3000;
const POLL_FOR = 30000;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export default function Report() {
  const { status, loading: statusLoading, error: statusError, supervision, refresh } =
    useInternshipStatus();
  const hasSupervisor = ["ACCEPTED", "ASSIGNED"].includes(supervision?.status);
  const canUpload = status === "approved" && hasSupervisor && !statusError;
  const [reports, setReports] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [file, setFile] = useState(null);
  const [phase, setPhase] = useState("idle");
  const [progress, setProgress] = useState(null);
  const [uploadError, setUploadError] = useState(null);
  const [downloadError, setDownloadError] = useState(null);
  const [timeoutVersion, setTimeoutVersion] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [downloading, setDownloading] = useState(null);
  const busy = phase !== "idle";

  const loadReports = useCallback(async () => {
    setError(null);
    const items = await listAllMyReports();
    setReports(items);
    return items;
  }, []);

  useEffect(() => {
    let active = true;
    loadReports()
      .catch(setError)
      .finally(() => {
        if (active) setLoading(false);
      });
    const refresh = () => loadReports().catch(setError);
    window.addEventListener(REPORTS_CHANGED_EVENT, refresh);
    return () => {
      active = false;
      window.removeEventListener(REPORTS_CHANGED_EVENT, refresh);
    };
  }, [loadReports]);

  async function upload() {
    if (!file || busy || !canUpload) return;
    setUploadError(null);
    setTimeoutVersion(null);
    if (file.size === 0 || (await file.slice(0, 5).text()) !== "%PDF-") {
      setUploadError("Le fichier sélectionné n’est pas un PDF valide.");
      return;
    }
    const previousVersion = Math.max(0, ...reports.map((item) => item.version));
    try {
      setPhase("uploading");
      setProgress(0);
      const presigned = await createReportUploadUrl();
      await uploadToPresignedPost(presigned, file, setProgress);
      setPhase("processing");
      const deadline = Date.now() + POLL_FOR;
      while (Date.now() < deadline) {
        await wait(POLL_EVERY);
        const items = await listAllMyReports();
        setReports(items);
        if (items.some((item) => item.version > previousVersion)) {
          setFile(null);
          window.dispatchEvent(new Event(REPORTS_CHANGED_EVENT));
          return;
        }
      }
      setTimeoutVersion(previousVersion);
    } catch (uploadFailure) {
      setUploadError(getReportErrorMessage(uploadFailure));
    } finally {
      setPhase("idle");
      setProgress(null);
    }
  }

  async function refreshTimedOutUpload() {
    setRefreshing(true);
    setError(null);
    try {
      const items = await loadReports();
      if (items.some((item) => item.version > timeoutVersion)) {
        setTimeoutVersion(null);
        window.dispatchEvent(new Event(REPORTS_CHANGED_EVENT));
      }
    } catch (loadFailure) {
      setError(loadFailure);
    } finally {
      setRefreshing(false);
    }
  }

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
      setDownloadError(downloadError);
    } finally {
      setDownloading(null);
    }
  }

  if (statusLoading || loading)
    return (
      <section className="student-page" aria-busy="true">
        <Skeleton />
        <Skeleton />
      </section>
    );

  return (
    <section className="student-page">
      <PageHeader
        eyebrow="Livrable final"
        title="Rapport de stage"
        subtitle="Déposez votre rapport PDF et suivez les avis de l’entreprise et de votre encadrant."
      />
      {statusError && (
        <ErrorBanner
          title="Impossible de vérifier les conditions de dépôt"
          message="Réessayez avant de déposer un rapport."
          onRetry={() => refresh()}
        />
      )}
      {error && (
        <ErrorBanner
          title="Impossible de charger les rapports"
          message={getReportErrorMessage(error)}
          onRetry={() => loadReports().catch(setError)}
        />
      )}
      {downloadError && (
        <ErrorBanner
          title="Impossible de télécharger le rapport"
          message={getReportErrorMessage(downloadError)}
          onClose={() => setDownloadError(null)}
        />
      )}
      {status !== "approved" && !statusError ? (
        <div className="report-locked">
          <strong>Une convention approuvée est nécessaire pour déposer un rapport.</strong>
          <p>Consultez votre convention pour suivre son avancement.</p>
          <Link className={buttonVariants.secondary} to="/student/convention">
            Voir ma convention
          </Link>
        </div>
      ) : status === "approved" ? (
        <>
          {!hasSupervisor && (
            <div className="report-locked">
              <strong>Un encadrant accepté ou affecté est nécessaire pour déposer un rapport.</strong>
              <p>Choisissez un encadrant avant de déposer votre rapport.</p>
              <Link className={buttonVariants.secondary} to="/student/encadrant">
                Choisir un encadrant
              </Link>
            </div>
          )}

          <section className="upload-card">
            <h3>Déposer votre rapport</h3>
            <p>Fichier PDF uniquement, 20 Mo maximum.</p>
            <FileDropzone
              label="Glissez votre rapport ici"
              hint="PDF uniquement, 20 Mo maximum"
              accept="application/pdf,.pdf"
              mimeTypes={["application/pdf"]}
              extensions={[".pdf"]}
              maxBytes={MAX_BYTES}
              typeError="Seuls les fichiers PDF sont acceptés."
              sizeError="Fichier trop volumineux (20 Mo maximum)."
              file={file}
              onFile={setFile}
              progress={busy ? progress : null}
              busy={busy}
              disabled={!canUpload}
              disabledMessage={
                statusError
                  ? "Les conditions de dépôt n’ont pas pu être vérifiées."
                  : "Choisissez d’abord un encadrant pour pouvoir déposer votre rapport."
              }
            />
            {uploadError && (
              <ErrorBanner title="Dépôt impossible" message={uploadError} />
            )}
            {timeoutVersion !== null && (
              <div className="report-locked" role="alert">
                <strong>Le fichier est en cours de traitement ou a été refusé</strong>
                <button
                  type="button"
                  className={buttonVariants.secondary}
                  disabled={refreshing}
                  onClick={refreshTimedOutUpload}
                >
                  {refreshing ? "Actualisation…" : "Actualiser"}
                </button>
              </div>
            )}
            <ActionButton
              className="mt-4"
              loading={busy}
              disabledReason={
                !file
                  ? "Choisissez d’abord un fichier PDF valide."
                  : statusError
                    ? "Les conditions de dépôt n’ont pas pu être vérifiées."
                    : !hasSupervisor
                      ? "Un encadrant accepté ou affecté est nécessaire."
                      : undefined
              }
              onClick={upload}
            >
              {phase === "uploading"
                ? `Envoi… ${progress ?? 0} %`
                : phase === "processing"
                  ? "Traitement du fichier…"
                  : "Déposer le rapport"}
            </ActionButton>
          </section>

          <section className="report-history">
            <h3>Historique des versions</h3>
            {reports.length ? (
              <div className="teacher-report-history">
                {reports.map((report) => (
                  <ReportVersionCard
                    key={report.version}
                    report={report}
                    downloading={downloading === report.version}
                    onDownload={() => void download(report)}
                    showRule={false}
                  />
                ))}
              </div>
            ) : (
              <EmptyState
                title="Aucune version déposée"
                message="Les versions envoyées apparaîtront ici avec les décisions et commentaires des évaluateurs."
              />
            )}
          </section>
        </>
      ) : null}
    </section>
  );
}
