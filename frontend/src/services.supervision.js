import { api } from "./api";

export const REAL = Object.freeze({
  supervision: true,
  teachers: true,
});

function encode(value) {
  return encodeURIComponent(value);
}

function queryString(params = {}) {
  const query = new URLSearchParams();
  for (const key of ["expertise", "status", "limit", "cursor"]) {
    if (params[key] !== undefined && params[key] !== null && params[key] !== "") {
      query.set(key, String(params[key]));
    }
  }
  const value = query.toString();
  return value ? `?${value}` : "";
}

function translateError(error) {
  const message = String(error?.message || "");
  let translated = message;

  if (/approved convention is required/i.test(message)) {
    translated = "Votre convention doit être approuvée avant de demander un encadrant.";
  } else if (/supervision request can no longer be created|already changed/i.test(message)) {
    translated = "La convention doit être approuvée et aucune demande ne doit déjà être en cours. Actualisez la page.";
  } else if (/only an existing supervised student can be reassigned|assignment has changed/i.test(message)) {
    translated = "Cet étudiant a déjà un encadrant ou son statut a changé. Actualisez la liste.";
  } else if (/teacher not found/i.test(message)) {
    translated = "L’enseignant demandé est introuvable.";
  } else if (/teacher must belong|student must belong|belongs to another teacher/i.test(message)) {
    translated = "L’étudiant et l’enseignant doivent appartenir à votre établissement.";
  } else if (/only a requested supervision can be answered|supervision request has already changed/i.test(message)) {
    translated = "Cette demande a déjà été traitée. Actualisez la liste.";
  } else if (error?.code === "NOT_FOUND") {
    translated = "La ressource demandée est introuvable.";
  } else if (error?.code === "FORBIDDEN") {
    translated = "Vous n’êtes pas autorisé à effectuer cette opération.";
  } else if (error?.code === "CONFLICT") {
    translated = "L’opération n’a pas pu aboutir car les données ont changé. Actualisez la page.";
  }

  return translated === message ? error : { ...error, message: translated };
}

async function request(operation) {
  try {
    return await operation();
  } catch (error) {
    throw translateError(error);
  }
}

export function listTeachers({ expertise, limit = 20, cursor } = {}) {
  return request(() =>
    api(`/v1/teachers${queryString({ expertise, limit, cursor })}`),
  );
}

export function getMySupervision() {
  return request(async () => {
    const response = await api("/v1/students/me/supervision");
    if (!response || !Object.prototype.hasOwnProperty.call(response, "supervision")) {
      throw {
        status: 502,
        code: "INVALID_RESPONSE",
        message: "La réponse de l’API de supervision est invalide.",
        details: {},
      };
    }
    return response.supervision;
  });
}

export function listSupervisionRequests({
  status,
  limit = 100,
  cursor,
} = {}) {
  return request(() =>
    api(
      `/v1/supervision/requests${queryString({
        status,
        limit,
        cursor,
      })}`,
    ),
  );
}

export async function requestSupervision(teacherId) {
  return request(async () => {
    await api("/v1/supervision/request", {
      method: "POST",
      body: { teacherId },
    });
    return getMySupervision();
  });
}

export async function respondToSupervision(studentId, decision) {
  return request(async () => {
    const updated = await api(
      `/v1/supervision/${encode(studentId)}/respond`,
      { method: "POST", body: { decision } },
    );
    await listSupervisionRequests({ status: decision });
    return updated;
  });
}

export function assignSupervisor(studentId, teacherId) {
  // NEEDS BACKEND: the handler should re-check that the student's convention is APPROVED.
  return request(() =>
    api(`/v1/supervision/${encode(studentId)}/assign`, {
      method: "POST",
      body: { teacherId },
    }),
  );
}
