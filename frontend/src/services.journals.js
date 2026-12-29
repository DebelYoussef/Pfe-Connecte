import { getUser } from "./auth";
import { api } from "./api";

export const REAL = { journals: true };
export const JOURNALS_CHANGED_EVENT = "pfe:journals-changed";

function localError(status, code, message, details = {}) {
  return { status, code, message, details };
}

export async function listStudentJournals(
  studentId,
  { limit = 100, cursor } = {},
) {
  if (!studentId)
    throw localError(
      401,
      "UNAUTHORIZED",
      "Votre session a expiré. Reconnectez-vous.",
    );
  if (REAL.journals) {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) query.set("cursor", cursor);
    return api(
      `/v1/students/${encodeURIComponent(studentId)}/journals?${query}`,
    );
  }
  const { canonicalStudentId, listMockJournalEntries } = await import(
    "./mock/journalStore"
  );
  const id = canonicalStudentId(studentId, getUser()?.email);
  return { items: listMockJournalEntries(id), nextCursor: null };
}

export async function listAllStudentJournals(studentId) {
  const items = [];
  let cursor;
  do {
    const page = await listStudentJournals(studentId, { limit: 100, cursor });
    items.push(...page.items);
    cursor = page.nextCursor || null;
  } while (cursor);
  return items.sort((left, right) => right.week.localeCompare(left.week));
}

export async function putJournalEntry(week, content) {
  if (REAL.journals) {
    return api(`/v1/journals/${encodeURIComponent(week)}`, {
      method: "PUT",
      body: { content },
    });
  }
  const { canonicalStudentId, putMockJournalEntry } = await import(
    "./mock/journalStore"
  );
  const user = getUser() || {};
  const name =
    [user.firstName, user.lastName].filter(Boolean).join(" ") ||
    user.email ||
    "Étudiant";
  return putMockJournalEntry(
    canonicalStudentId(user.userId, user.email),
    week,
    content,
    name,
  );
}

export async function validateJournalEntry(
  studentId,
  week,
  comment = "",
) {
  const value = String(comment ?? "").trim();
  if (value.length > 1000) {
    throw localError(
      400,
      "BAD_REQUEST",
      "Le commentaire ne peut pas dépasser 1 000 caractères.",
      { field: "comment" },
    );
  }
  if (REAL.journals) {
    const result = await api(
      `/v1/journals/${encodeURIComponent(studentId)}/${encodeURIComponent(week)}/validate`,
      {
        method: "POST",
        body: value ? { comment: value } : {},
      },
    );
    if (typeof window !== "undefined")
      window.dispatchEvent(new Event(JOURNALS_CHANGED_EVENT));
    return result;
  }
  const { validateMockJournalEntry } = await import("./mock/journalStore");
  return validateMockJournalEntry(
    studentId,
    week,
    value,
    getUser()?.userId || "",
  );
}

export async function requestJournalChanges(
  studentId,
  week,
  comment,
) {
  const value = String(comment ?? "").trim();
  if (!value || value.length > 1000) {
    throw localError(
      400,
      "BAD_REQUEST",
      "Le commentaire doit contenir de 1 à 1 000 caractères.",
      { field: "comment" },
    );
  }
  if (REAL.journals) {
    const result = await api(
      `/v1/journals/${encodeURIComponent(studentId)}/${encodeURIComponent(week)}/request-changes`,
      { method: "POST", body: { comment: value } },
    );
    if (typeof window !== "undefined")
      window.dispatchEvent(new Event(JOURNALS_CHANGED_EVENT));
    return result;
  }
  const { requestMockJournalChanges } = await import("./mock/journalStore");
  return requestMockJournalChanges(
    studentId,
    week,
    value,
    getUser()?.companyName || "Entreprise",
  );
}

export function getJournalErrorMessage(error) {
  const message = error?.message?.toLowerCase() || "";
  if (error?.code === "JOURNAL_COUNT_INCOMPLETE")
    return "Le nombre complet d’entrées ne peut pas être calculé à partir de la première page chargée.";
  if (error?.status === 401 || error?.code === "UNAUTHORIZED")
    return "Votre session a expiré. Reconnectez-vous puis réessayez.";
  if (error?.code === "JOURNAL_VALIDATED")
    return "Cette entrée a déjà été validée et ne peut plus être modifiée.";
  if (error?.code === "JOURNAL_NOT_SUBMITTED")
    return "Cette entrée n’est plus en attente d’une décision. Le journal a peut-être déjà changé.";
  if (error?.status === 403 || error?.code === "FORBIDDEN")
    return "Ce journal n’est pas accessible à votre compte.";
  if (
    error?.status === 400 &&
    (error?.details?.field === "week" || message.includes("week"))
  )
    return "Le format de la semaine est invalide.";
  if (error?.status === 400 && error?.details?.field === "comment")
    return "Le commentaire doit contenir de 1 à 1 000 caractères.";
  if (error?.status === 409 || error?.code === "CONFLICT") {
    if (message.includes("approved convention"))
      return "Une convention approuvée est nécessaire pour enregistrer le journal.";
    return "Le journal a changé. Actualisez-le puis réessayez.";
  }
  if (error?.status === 404 || error?.code === "NOT_FOUND")
    return "Le journal demandé est introuvable.";
  if (error?.code === "NETWORK_ERROR")
    return "Serveur injoignable. Vérifiez votre connexion puis réessayez.";
  if (error?.status === 400 || error?.code === "BAD_REQUEST")
    return "Les informations du journal sont invalides.";
  return "Une erreur est survenue. Veuillez réessayer.";
}
