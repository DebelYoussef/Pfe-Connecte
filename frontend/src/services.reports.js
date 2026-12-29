import { api } from "./api";

export const REAL = { reports: true };
export const REPORTS_CHANGED_EVENT = "pfe:reports-data-changed";

export async function createReportUploadUrl({ title } = {}) {
  const body = title === undefined ? undefined : { title };
  return api("/v1/students/me/report-upload-url", {
    method: "POST",
    ...(body ? { body } : {}),
  });
}

export async function listMyReports({ limit = 100, cursor } = {}) {
  const query = new URLSearchParams({ limit: String(limit) });
  if (cursor) query.set("cursor", cursor);
  return api(`/v1/students/me/reports?${query}`);
}

export async function listReports({
  scope = "pending",
  limit = 100,
  cursor,
} = {}) {
  const query = new URLSearchParams({ scope, limit: String(limit) });
  if (cursor) query.set("cursor", cursor);
  return api(`/v1/reports?${query}`);
}

export async function listAllMyReports() {
  const items = [];
  let cursor;
  do {
    const page = await listMyReports({ limit: 100, cursor });
    items.push(...page.items);
    cursor = page.nextCursor || null;
  } while (cursor);
  return items.sort((left, right) => right.version - left.version);
}

export async function listAllReports({ scope = "pending" } = {}) {
  const items = [];
  let cursor;
  do {
    const page = await listReports({ scope, limit: 100, cursor });
    items.push(...page.items);
    cursor = page.nextCursor || null;
  } while (cursor);
  return items;
}

export async function getPendingReportCount() {
  return (await listAllReports({ scope: "pending" })).length;
}

export async function getReportPdfUrl(studentId, version) {
  return api(
    `/v1/reports/${encodeURIComponent(studentId)}/${encodeURIComponent(version)}/pdf-url`,
  );
}

export async function reviewReport(
  studentId,
  version,
  { decision, comment = "" } = {},
) {
  if (!["APPROVED", "CHANGES_REQUESTED"].includes(decision)) {
    throw {
      status: 400,
      code: "VALIDATION_ERROR",
      message: "La décision est invalide.",
      details: {},
    };
  }
  const normalizedComment = String(comment).trim();
  if (normalizedComment.length > 2000) {
    throw {
      status: 400,
      code: "VALIDATION_ERROR",
      message: "Le commentaire ne peut pas dépasser 2000 caractères.",
      details: {},
    };
  }
  if (decision === "CHANGES_REQUESTED" && !normalizedComment) {
    throw {
      status: 400,
      code: "VALIDATION_ERROR",
      message: "Un commentaire est obligatoire pour demander des modifications.",
      details: {},
    };
  }
  const result = await api(
    `/v1/reports/${encodeURIComponent(studentId)}/${encodeURIComponent(version)}/review`,
    {
      method: "POST",
      body: {
        decision,
        ...(decision === "CHANGES_REQUESTED"
          ? { comment: normalizedComment }
          : {}),
      },
    },
  );
  if (typeof window !== "undefined")
    window.dispatchEvent(new Event(REPORTS_CHANGED_EVENT));
  return result;
}

export function getReportErrorMessage(error) {
  const message = error?.message?.toLowerCase() || "";
  if (error?.status === 409 || error?.code === "CONFLICT") {
    if (message.includes("approved convention"))
      return "Une convention approuvée est nécessaire pour déposer un rapport.";
    if (message.includes("supervisor"))
      return "Un encadrant accepté ou affecté est nécessaire pour déposer un rapport.";
    if (message.includes("newer version"))
      return "Une version plus récente existe déjà. Actualisez la liste des rapports.";
    if (message.includes("already been decided"))
      return "Cette version a déjà reçu votre décision.";
    if (message.includes("report changed"))
      return "Le rapport a été modifié. Actualisez la liste puis réessayez.";
  }
  if (error?.status === 413 || error?.code === "PAYLOAD_TOO_LARGE")
    return "Le fichier dépasse la taille maximale autorisée de 20 Mo.";
  if (error?.status === 403 || error?.code === "FORBIDDEN")
    return "Vous n’êtes pas autorisé à accéder à ce rapport.";
  if (error?.status === 404 || error?.code === "NOT_FOUND")
    return "Cette version de rapport est introuvable.";
  if (error?.code === "NETWORK_ERROR")
    return "Serveur injoignable. Vérifiez votre connexion puis réessayez.";
  if (error?.code === "VALIDATION_ERROR")
    return "Les informations du rapport sont invalides. Vérifiez le commentaire puis réessayez.";
  return "Une erreur est survenue. Veuillez réessayer.";
}
