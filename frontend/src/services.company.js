import { api } from "./api";
import { getUser } from "./auth";

export const REAL = {
  me: true,
  offers: true,
  applications: true,
  conventions: false,
  journals: false,
  reports: false,
  notifications: false,
};

const OFFER_EXTRA_PREFIX = "offer-extras-";
const COMPANY_ACTIONS = new Set(["in_progress", "accept", "reject"]);
const OFFER_UPDATE_FIELDS = new Set([
  "title",
  "description",
  "keywords",
  "skills",
  "gouvernorat",
  "durationWeeks",
  "status",
]);

function normalizeText(value) {
  return value
    .trim()
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
}

function normalizeList(values = []) {
  return [...new Set(values.map(normalizeText).filter(Boolean))];
}

function extrasFor(offerId) {
  try {
    const stored = localStorage.getItem(`${OFFER_EXTRA_PREFIX}${offerId}`);
    return stored ? JSON.parse(stored) : {};
  } catch {
    return {};
  }
}

function adaptOffer(offer) {
  const user = getUser();
  return {
    ...offer,
    companyName: user?.companyName || user?.email || "Entreprise",
    workMode: extrasFor(offer.offerId).workMode || "",
  };
}

function adaptApplication(application, offersById = {}) {
  const studentId = application.studentId || "";
  return {
    ...application,
    offerTitle: offersById[application.offerId]?.title || "Offre",
    studentName:
      application.studentName ??
      `Candidat ${studentId.slice(0, 6) || "inconnu"}`,
  };
}

function queryString(params) {
  const query = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      query.set(key, String(value));
    }
  });
  const serialized = query.toString();
  return serialized ? `?${serialized}` : "";
}

export async function listMyOffers({ status, limit = 20, cursor } = {}) {
  const page = await api(
    `/v1/offers${queryString({ mine: true, limit, cursor })}`,
  );
  const items = (page.items || []).map(adaptOffer);
  return {
    items: status ? items.filter((offer) => offer.status === status) : items,
    nextCursor: page.nextCursor ?? null,
  };
}

export async function getOffer(offerId) {
  return adaptOffer(await api(`/v1/offers/${encodeURIComponent(offerId)}`));
}

export async function createOffer(payload) {
  const { workMode = "", title, description, keywords, skills, gouvernorat, durationWeeks } = payload;
  const created = await api("/v1/offers", {
    method: "POST",
    body: {
      title,
      description,
      keywords: normalizeList(keywords),
      skills: normalizeList(skills),
      gouvernorat,
      durationWeeks,
    },
  });
  if (workMode) {
    localStorage.setItem(
      `${OFFER_EXTRA_PREFIX}${created.offerId}`,
      JSON.stringify({ workMode }),
    );
  }
  return adaptOffer(created);
}

export async function updateOffer(offerId, patch) {
  const body = {};
  Object.entries(patch).forEach(([key, value]) => {
    if (key === "workMode") {
      localStorage.setItem(
        `${OFFER_EXTRA_PREFIX}${offerId}`,
        JSON.stringify({ workMode: value }),
      );
    } else if (OFFER_UPDATE_FIELDS.has(key)) {
      body[key] = ["keywords", "skills"].includes(key)
        ? normalizeList(value)
        : value;
    }
  });
  if (Object.keys(body).length === 0) {
    return getOffer(offerId);
  }
  const updated = await api(`/v1/offers/${encodeURIComponent(offerId)}`, {
    method: "PATCH",
    body,
  });
  return adaptOffer(updated);
}

export async function listOfferApplications(
  offerId,
  { limit = 100, cursor, offersById = {} } = {},
) {
  const page = await api(
    `/v1/offers/${encodeURIComponent(offerId)}/applications${queryString({
      limit,
      cursor,
    })}`,
  );
  return {
    items: (page.items || []).map((item) => adaptApplication(item, offersById)),
    nextCursor: page.nextCursor ?? null,
  };
}

export async function actOnApplication(
  offerId,
  studentId,
  action,
  offersById = {},
) {
  if (!COMPANY_ACTIONS.has(action)) {
    throw new TypeError("Action non autorisée pour une entreprise.");
  }
  const updated = await api(
    `/v1/applications/${encodeURIComponent(offerId)}/${encodeURIComponent(studentId)}`,
    { method: "PATCH", body: { action } },
  );
  return adaptApplication(updated, offersById);
}
