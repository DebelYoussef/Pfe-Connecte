import { Download, FileText } from "lucide-react";
import ReportDecisionRow from "./ReportDecisionRow";
import StatusBadge from "../ui/StatusBadge";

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

export default function ReportVersionCard({
  report,
  downloadUrl,
  onDownload,
  downloading = false,
  actions,
  showRule = true,
}) {
  const hash = report.sha256 || report.pdfSha256 || "";
  return (
    <article className="rounded-[4px] border border-[var(--border)] bg-[var(--surface)] p-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-[var(--primary)]">
            <FileText size={18} aria-hidden="true" />
            <h3 className="m-0 text-base font-semibold text-[var(--text)]">
              Version {report.version}
            </h3>
          </div>
          <p className="mb-0 mt-1 text-xs text-[var(--muted)]">
            Déposée le {formatDate(report.submittedAt)}
          </p>
          {(report.title || report.offerTitle) && (
            <p className="mb-0 mt-1 text-sm text-[var(--text)]">
              {report.title || report.offerTitle}
            </p>
          )}
        </div>
        <StatusBadge status={report.status} />
      </header>
      <p className="my-4 flex flex-wrap items-center gap-2 text-xs text-[var(--muted)]">
        SHA-256 <code>{hash.slice(0, 16)}</code>
      </p>
      <div className="grid gap-3 md:grid-cols-2">
        <ReportDecisionRow
          label="Entreprise"
          decision={report.companyDecision}
          comment={report.companyComment}
        />
        <ReportDecisionRow
          label="Encadrant"
          decision={report.teacherDecision}
          comment={report.teacherComment}
        />
      </div>
      {showRule && (
        <div className="mt-4 border-l-[3px] border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-xs leading-relaxed text-[var(--muted)]">
          Le rapport est validé uniquement si l’entreprise et l’encadrant
          l’approuvent. Chaque nouveau dépôt remet les deux avis à zéro.
        </div>
      )}
      {(downloadUrl || onDownload || actions) && (
        <footer className="mt-4 flex flex-wrap items-center gap-2">
          {downloadUrl && (
            <a
              href={downloadUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex min-h-9 items-center justify-center gap-2 rounded-[4px] border border-[var(--border)] bg-[var(--surface)] px-3 text-xs font-medium text-[var(--primary)] no-underline"
            >
              <Download size={15} />
              Télécharger
            </a>
          )}
          {onDownload && (
            <button
              type="button"
              className="inline-flex min-h-9 items-center justify-center gap-2 rounded-[4px] border border-[var(--border)] bg-[var(--surface)] px-3 text-xs font-medium text-[var(--primary)] disabled:cursor-not-allowed disabled:opacity-60"
              onClick={onDownload}
              disabled={downloading}
            >
              <Download size={15} />
              {downloading ? "Chargement…" : "Télécharger"}
            </button>
          )}
          {actions}
        </footer>
      )}
    </article>
  );
}
