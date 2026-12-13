import { api } from "./api";
import {
  getConventions as mockListConventions,
  getConvention as mockGetConvention,
  getConventionTemplate,
  putConventionTemplate,
  saveFields as mockSaveFields,
  signConvention as mockSignConvention,
  rejectConvention as mockRejectConvention,
  requestModification as mockRequestModification,
  correctConvention as mockCorrectConvention,
  resubmitConvention as mockResubmitConvention,
  toConventionView,
} from "./mock/conventionStore";

export const REAL = Object.freeze({
  conventions: true,
  templates: true,
  deadline: true,
  pdf: true,
  verify: true,
});

function enc(value) {
  return encodeURIComponent(value);
}

function qs(params = {}) {
  const search = new URLSearchParams();
  if (params.withoutSupervisor !== undefined) {
    search.set("withoutSupervisor", String(params.withoutSupervisor));
  }
  if (params.limit) search.set("limit", String(params.limit));
  if (params.cursor) search.set("cursor", params.cursor);
  const value = search.toString();
  return value ? `?${value}` : "";
}

function adaptConvention(value) {
  if (!value) return null;
  return {
    ...value,
    conventionId: value.conventionId ?? value.id,
    templateSnapshot: value.templateSnapshot ?? value.template?.snapshot ?? null,
    values: value.values ?? {},
    completion: value.completion ?? { student: { done: 0, total: 0 }, company: { done: 0, total: 0 }, complete: false },
    signatures: value.signatures ?? [],
    events: value.events ?? [],
    currentActorId: value.currentActorId ?? null,
    shortRef: value.shortRef ?? null,
  };
}

export async function listConventions(params = {}) {
  if (!REAL.conventions) {
    const items = await mockListConventions();
    return { items: items.map(toConventionView), nextCursor: null };
  }
  const res = await api(`/v1/conventions${qs(params)}`);
  return {
    items: (res.items ?? []).map(adaptConvention),
    nextCursor: res.nextCursor ?? null,
  };
}

export async function getConvention(id) {
  if (!REAL.conventions) return toConventionView(await mockGetConvention(id));
  return adaptConvention(await api(`/v1/conventions/${enc(id)}`));
}

export async function saveFields(id, values) {
  if (!REAL.conventions) {
    return toConventionView(await mockSaveFields(id, values));
  }
  return adaptConvention(
    await api(`/v1/conventions/${enc(id)}/fields`, {
      method: "PUT",
      body: { values },
    }),
  );
}

export async function signConvention(id) {
  if (!REAL.conventions) return toConventionView(await mockSignConvention(id));
  return adaptConvention(
    await api(`/v1/conventions/${enc(id)}/sign`, { method: "POST" }),
  );
}

export async function rejectConvention(id, reason) {
  if (!REAL.conventions) {
    return toConventionView(await mockRejectConvention(id, { reason }));
  }
  return adaptConvention(
    await api(`/v1/conventions/${enc(id)}/reject`, {
      method: "POST",
      body: { reason },
    }),
  );
}

export async function requestModification(id, reason = "") {
  if (!REAL.conventions) {
    return toConventionView(await mockRequestModification(id, reason));
  }
  const body = reason ? { reason } : undefined;
  return adaptConvention(
    await api(`/v1/conventions/${enc(id)}/request-modification`, {
      method: "POST",
      body,
    }),
  );
}

export async function correctConvention(id, payload) {
  if (!REAL.conventions) {
    return toConventionView(await mockCorrectConvention(id, payload));
  }
  return adaptConvention(
    await api(`/v1/conventions/${enc(id)}`, {
      method: "PUT",
      body: payload,
    }),
  );
}

export async function resubmitConvention(id) {
  if (!REAL.conventions) return toConventionView(await mockResubmitConvention(id));
  return adaptConvention(
    await api(`/v1/conventions/${enc(id)}/submit`, { method: "POST" }),
  );
}

export async function getPdfUrl(id) {
  if (!REAL.pdf) {
    const convention = await mockGetConvention(id);
    return { url: "", expiresIn: 0, kind: convention?.state === "APPROVED" ? "FINAL" : "PREVIEW" };
  }
  return api(`/v1/conventions/${enc(id)}/pdf-url`);
}

export async function getTemplate() {
  if (!REAL.templates) return getConventionTemplate();
  return api("/v1/templates/convention");
}

export async function putTemplate(template) {
  if (!REAL.templates) return putConventionTemplate(template);
  return api("/v1/templates/convention", { method: "PUT", body: template });
}

export async function getDeadline() {
  if (!REAL.deadline) return { deadline: "2027-02-15", deadlineEnabled: true };
  return api("/v1/settings/deadline");
}

export async function putDeadline(deadline) {
  if (!REAL.deadline) return { ...deadline };
  return api("/v1/settings/deadline", { method: "PUT", body: deadline });
}

export async function verifyConvention(id) {
  if (!REAL.verify) {
    const convention = await mockGetConvention(id);
    if (convention?.state === "APPROVED") {
      return {
        verified: true,
        message: "Convention vérifiée et validée",
        shortRef: convention.shortRef,
        approvedAt: convention.approvedAt,
        etab: convention.etab,
      };
    }
    return { verified: false, message: "Convention non vérifiée" };
  }

  const baseUrl = (import.meta.env.VITE_API_URL || "").replace(/\/+$/, "");
  let response;
  try {
    response = await fetch(`${baseUrl}/v1/verify/${enc(id)}`, {
      method: "GET",
      headers: {},
    });
  } catch {
    throw { status: 0, code: "NETWORK_ERROR", message: "Serveur injoignable", details: {} };
  }
  const text = await response.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = {};
    }
  }
  if (!response.ok) {
    const error = data?.error ?? {};
    throw {
      status: response.status,
      code: error.code ?? "HTTP_ERROR",
      message: error.message ?? "Une erreur est survenue",
      details: error.details ?? {},
    };
  }
  return data;
}
