function decisionLabel(decision) {
  if (decision === "APPROVED") return "Approuvé";
  if (decision === "CHANGES_REQUESTED") return "Modifications demandées";
  return "En attente";
}

export default function ReportDecisionRow({ label, decision, comment }) {
  return (
    <div className="min-w-0 rounded-[4px] border border-[var(--border)] p-3">
      <div className="flex items-center justify-between gap-2">
        <strong className="text-[13px] text-[var(--text)]">{label}</strong>
        <span
          className={
            decision
              ? "text-xs text-[var(--primary)]"
              : "text-xs text-[var(--muted)]"
          }
        >
          {decisionLabel(decision)}
        </span>
      </div>
      {comment && (
        <p className="mb-0 mt-2 text-xs leading-relaxed text-[var(--muted)]">
          {comment}
        </p>
      )}
    </div>
  );
}
