import { getToken, getUser, saveSession } from "./auth";
import { api } from "./api";
import {
  REAL as CONVENTION_REAL,
  listConventions as listRealConventions,
  getConvention as getRealConvention,
  saveFields as saveRealConventionFields,
  signConvention as signRealConvention,
  rejectConvention as rejectRealConvention,
  requestModification as requestRealModification,
  getPdfUrl as getRealPdfUrl,
} from "./services.conventions";
import {
  getCompanyConventionActionCount,
  getConvention as getMockConvention,
  getConventions as listMockConventions,
  rejectConvention as rejectMockConvention,
  requestModification,
  saveFields,
  signConvention as signMockConvention,
  toConventionView,
} from "./mock/conventionStore";
import {
  REAL as NOTIFICATIONS_REAL,
  listNotifications as listRealNotifications,
  markNotificationRead as markRealNotificationRead,
  markAllRead as markAllRealNotificationsRead,
} from "./services.notifications";
import {
  REAL as REPORTS_REAL,
  getPendingReportCount,
  getReportPdfUrl as getRealReportPdfUrl,
  listReports as listRealReports,
  reviewReport as reviewRealReport,
} from "./services.reports";
import {
  REAL as JOURNALS_REAL,
  listStudentJournals as listRealStudentJournals,
  requestJournalChanges as requestRealJournalChanges,
  validateJournalEntry as validateRealJournalEntry,
} from "./services.journals";

export const REAL = {
  me: true,
  offers: true,
  applications: true,
  conventions: CONVENTION_REAL.conventions,
  journals: JOURNALS_REAL.journals,
  reports: REPORTS_REAL.reports,
  notifications: NOTIFICATIONS_REAL.notifications,
  pdf: CONVENTION_REAL.pdf,
};

export const COMPANY_DATA_CHANGED_EVENT = "pfe:company-data-changed";
export const COMPANY_APPLICATIONS_CHANGED_EVENT = "pfe:company-applications-changed";
let companyJournalOverviewPromise = null;

const WAIT_MS = 60;
const OFFER_STATUSES = ["OPEN", "CLOSED", "FILLED"];
const APPLICATION_STATUSES = [
  "PENDING",
  "VIEWED",
  "IN_PROGRESS",
  "ACCEPTED",
  "REJECTED",
  "CONFIRMED",
  "DECLINED",
  "WITHDRAWN",
];
const GOUVERNORATS = [
  "Tunis",
  "Sousse",
  "Sfax",
  "Monastir",
  "Nabeul",
  "Gabès",
  "Gafsa",
  "Bizerte",
];
const WORK_MODES = ["ONSITE", "HYBRID", "REMOTE"];
const ID = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const OTHER_COMPANY_ID = ID(999);
const FOREIGN_OFFER_ID = ID(199);
const stores = new Map();
const companyOfferCache = new Map();
const offerApplicationsCache = new Map();
// NOT IN API YET: logo, contact email, sector, size, gouvernorat, description and links.
const PROFILE_EXTRA_DEFAULTS = {
  avatarUrl: null,
  bio: "",
  contactEmail: "",
  sector: "",
  size: "",
  gouvernorat: "",
  links: { website: "", linkedin: "" },
};
const PROFILE_EXTRA_KEYS = Object.keys(PROFILE_EXTRA_DEFAULTS);
const profileExtrasKey = (userId) => `profile-extras-${userId}`;

function notifyCompanyDataChanged() {
  companyJournalOverviewPromise = null;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(COMPANY_DATA_CHANGED_EVENT));
  }
}

function notifyCompanyApplicationsChanged() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(COMPANY_APPLICATIONS_CHANGED_EVENT));
  }
}

function offerExtrasKey(offerId) {
  return `offer-extras-${offerId}`;
}

function readOfferExtras(offerId) {
  try {
    const extras = JSON.parse(localStorage.getItem(offerExtrasKey(offerId)) || "{}");
    return extras && typeof extras === "object" ? extras : {};
  } catch {
    return {};
  }
}

function saveOfferExtras(offerId, patch) {
  const extras = { ...readOfferExtras(offerId), ...patch };
  localStorage.setItem(offerExtrasKey(offerId), JSON.stringify(extras));
  return extras;
}

function adaptCompanyOffer(offer) {
  if (!offer) return offer;
  const user = getUser() || {};
  const adapted = {
    ...offer,
    companyName: user.companyName?.trim() || user.email || "Entreprise",
    workMode: readOfferExtras(offer.offerId).workMode || null,
    keywords: offer.keywords ?? [],
    skills: offer.skills ?? [],
    similar: offer.similar ?? [],
  };
  companyOfferCache.set(adapted.offerId, adapted);
  return adapted;
}

function adaptCompanyApplication(application) {
  const offer = companyOfferCache.get(application.offerId);
  return {
    ...application,
    offerTitle: offer?.title || "Offre indisponible",
    studentName:
      application.studentName ??
      `Candidat ${String(application.studentId || "").slice(0, 6)}`,
  };
}

function countApplicationStatuses(applications) {
  const counts = Object.fromEntries(
    APPLICATION_STATUSES.map((status) => [status, 0]),
  );
  for (const application of applications) {
    if (counts[application.status] !== undefined) counts[application.status] += 1;
  }
  return { ...counts, total: applications.length };
}

export function getLoadedOfferApplicationCounts() {
  const result = {};
  for (const [offerId, cache] of offerApplicationsCache) {
    if (!cache.loaded) continue;
    const counts = countApplicationStatuses([...cache.items.values()]);
    result[offerId] = {
      total: counts.total,
      toProcess: counts.PENDING + counts.VIEWED,
    };
  }
  return result;
}

export function getCompanyApplicationsToProcessCount() {
  if (!REAL.applications) {
    const store = optionalStore();
    const companyId = getUser()?.userId;
    return (
      store?.applications.filter(
        (application) =>
          application.companyId === companyId &&
          ["PENDING", "VIEWED"].includes(application.status),
      ).length || 0
    );
  }
  const counts = getLoadedOfferApplicationCounts();
  if (!Object.keys(counts).length) return undefined;
  return Object.values(counts).reduce((total, item) => total + item.toProcess, 0);
}

const wait = (value) =>
  new Promise((resolve) => setTimeout(() => resolve(value), WAIT_MS));
const fail = (status, code, message, details = {}) => ({
  status,
  code,
  message,
  details,
});
const copy = (value) => JSON.parse(JSON.stringify(value));

function readCompanyProfileExtras(userId) {
  if (!userId) {
    throw fail(401, "UNAUTHENTICATED", "La session utilisateur est introuvable.");
  }
  let raw;
  try {
    raw = window.localStorage.getItem(profileExtrasKey(userId));
  } catch {
    throw fail(500, "PROFILE_STORAGE_ERROR", "Les informations complémentaires du profil sont indisponibles.");
  }
  if (!raw) return { ...PROFILE_EXTRA_DEFAULTS, links: { ...PROFILE_EXTRA_DEFAULTS.links } };

  let stored;
  try {
    stored = JSON.parse(raw);
  } catch {
    throw fail(500, "PROFILE_STORAGE_ERROR", "Les informations complémentaires du profil sont illisibles.");
  }
  if (!stored || typeof stored !== "object" || Array.isArray(stored)) {
    throw fail(500, "PROFILE_STORAGE_ERROR", "Les informations complémentaires du profil sont invalides.");
  }
  const fields = Object.fromEntries(
    PROFILE_EXTRA_KEYS.filter((field) => stored[field] !== undefined).map((field) => [field, stored[field]]),
  );
  const links =
    fields.links && typeof fields.links === "object" && !Array.isArray(fields.links)
      ? fields.links
      : {};
  return {
    ...PROFILE_EXTRA_DEFAULTS,
    ...fields,
    links: { ...PROFILE_EXTRA_DEFAULTS.links, ...links },
  };
}

function saveCompanyProfileExtras(userId, partial) {
  const current = readCompanyProfileExtras(userId);
  const partialLinks =
    partial.links && typeof partial.links === "object" && !Array.isArray(partial.links)
      ? partial.links
      : {};
  const next = {
    ...current,
    ...partial,
    links: { ...current.links, ...partialLinks },
  };
  try {
    window.localStorage.setItem(profileExtrasKey(userId), JSON.stringify(next));
  } catch {
    throw fail(500, "PROFILE_STORAGE_ERROR", "Les informations complémentaires n’ont pas pu être enregistrées localement.");
  }
  return next;
}

function syncCompanySession(user) {
  const token = getToken();
  if (!token) return;
  const current = getUser() || {};
  const next = { ...current, ...user };
  if (JSON.stringify(next) !== JSON.stringify(current)) {
    saveSession({ token, user: next });
  }
}

function assertCompanyUser(user) {
  if (!user || typeof user !== "object" || Array.isArray(user)) {
    throw fail(502, "INVALID_PROFILE_RESPONSE", "Les informations du profil sont indisponibles.");
  }
  return user;
}

function daysAgo(days, hours = 0) {
  const date = new Date();
  date.setDate(date.getDate() - days);
  date.setHours(date.getHours() - hours);
  return date.toISOString();
}

function currentIsoWeek(offset = 0) {
  const date = new Date();
  const utc = new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()));
  const day = utc.getUTCDay() || 7;
  utc.setUTCDate(utc.getUTCDate() - day + 1 + offset * 7);
  const thursday = new Date(utc);
  thursday.setUTCDate(utc.getUTCDate() + 3);
  const year = thursday.getUTCFullYear();
  const firstThursday = new Date(Date.UTC(year, 0, 4));
  firstThursday.setUTCDate(
    firstThursday.getUTCDate() - (firstThursday.getUTCDay() || 7) + 4,
  );
  const week = 1 + Math.round((thursday - firstThursday) / 604800000);
  return `${year}-W${String(week).padStart(2, "0")}`;
}

function createId() {
  if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (char) => {
    const random = Math.floor(Math.random() * 16);
    return (char === "x" ? random : (random & 0x3) | 0x8).toString(16);
  });
}

// NOT IN API YET: student names are display enrichments for the mock company area.
const STUDENTS = [
  { firstName: "Amira", lastName: "Ben Salah", specialty: "Génie logiciel", etab: "Institut A", gouvernorat: "Tunis", skills: ["react", "javascript", "sql"] },
  { firstName: "Youssef", lastName: "Debel", specialty: "Réseaux", etab: "Institut B", gouvernorat: "Sousse", skills: ["linux", "cisco", "python"] },
  { firstName: "Inès", lastName: "Mansouri", specialty: "Data science", etab: "Institut A", gouvernorat: "Sfax", skills: ["python", "pandas", "sql"] },
  { firstName: "Mehdi", lastName: "Trabelsi", specialty: "Systèmes embarqués", etab: "Institut B", gouvernorat: "Monastir", skills: ["c", "linux", "iot"] },
  { firstName: "Sarra", lastName: "Jlassi", specialty: "Génie logiciel", etab: "Institut A", gouvernorat: "Nabeul", skills: ["java", "spring", "docker"] },
  { firstName: "Omar", lastName: "Gharbi", specialty: "Data science", etab: "Institut B", gouvernorat: "Gabès", skills: ["python", "machine learning", "git"] },
];

// NOT IN API YET: workMode is stored only as an offer presentation enrichment.
const OFFER_SEEDS = [
  {
    title: "Développement d’une plateforme React",
    description: "Concevoir et développer des interfaces accessibles pour une plateforme web métier.",
    keywords: ["frontend", "react", "accessibilité"],
    skills: ["react", "javascript", "css"],
    gouvernorat: "Tunis",
    durationWeeks: 16,
    status: "OPEN",
    createdDaysAgo: 3,
    workMode: "HYBRID",
    similar: [{ subjectId: "SUJET-ARCH-01", score: 0.87 }],
  },
  {
    title: "Analyse de données sur les flux urbains",
    description: "Préparer des jeux de données et construire des indicateurs de mobilité.",
    keywords: ["data", "mobilité", "analyse"],
    skills: ["python", "pandas", "sql"],
    gouvernorat: "Sousse",
    durationWeeks: 20,
    status: "OPEN",
    createdDaysAgo: 8,
    workMode: "ONSITE",
    similar: [],
  },
  {
    title: "Sécurisation d’une application web",
    description: "Étudier les contrôles d’accès et améliorer la sécurité d’une application.",
    keywords: ["sécurité", "web", "authentification"],
    skills: ["linux", "javascript", "tests"],
    gouvernorat: "Sfax",
    durationWeeks: 24,
    status: "OPEN",
    createdDaysAgo: 12,
    workMode: "REMOTE",
    similar: [],
  },
  {
    title: "Automatisation des déploiements cloud",
    description: "Mettre en place des pipelines de livraison et documenter leur exploitation.",
    keywords: ["cloud", "déploiement", "automatisation"],
    skills: ["docker", "git", "linux"],
    gouvernorat: "Monastir",
    durationWeeks: 12,
    status: "CLOSED",
    createdDaysAgo: 20,
    workMode: "HYBRID",
    similar: [],
  },
  {
    title: "Système embarqué pour capteurs",
    description: "Prototyper la collecte et la transmission de mesures issues de capteurs.",
    keywords: ["embarqué", "capteurs", "iot"],
    skills: ["c", "iot", "linux"],
    gouvernorat: "Nabeul",
    durationWeeks: 16,
    status: "FILLED",
    createdDaysAgo: 29,
    workMode: "ONSITE",
    similar: [],
  },
];

const APP_SEEDS = [
  { student: 0, offer: 0, status: "PENDING", days: 1 },
  { student: 1, offer: 0, status: "VIEWED", days: 2 },
  { student: 2, offer: 1, status: "IN_PROGRESS", days: 3 },
  { student: 3, offer: 2, status: "ACCEPTED", days: 4 },
  { student: 4, offer: 3, status: "REJECTED", days: 5 },
  { student: 5, offer: 4, status: "DECLINED", days: 6 },
  { student: 1, offer: 1, status: "WITHDRAWN", days: 7 },
  { student: 0, offer: 1, status: "CONFIRMED", days: 18 },
  { student: 2, offer: 2, status: "CONFIRMED", days: 35 },
  { student: 4, offer: 4, status: "CONFIRMED", days: 24 },
  { student: 5, offer: 3, status: "CONFIRMED", days: 30 },
];

function createApplication(seed, companyId, offers) {
  const createdAt = daysAgo(seed.days);
  const viewedAt =
    seed.status === "PENDING" || seed.status === "WITHDRAWN"
      ? undefined
      : daysAgo(seed.days - 0.25);
  const updatedAt =
    seed.status === "PENDING" ? createdAt : daysAgo(Math.max(0, seed.days - 0.5));
  return {
    studentId: ID(seed.student + 1),
    offerId: offers[seed.offer].offerId,
    companyId,
    status: seed.status,
    createdAt,
    updatedAt,
    ...(viewedAt ? { viewedAt } : {}),
  };
}

function createEvent(conventionId, type, actorId, actorRole, fromState, toState, timestamp, extra = {}) {
  return {
    conventionId,
    timestamp,
    type,
    actorId,
    actorRole,
    ...(fromState ? { fromState } : {}),
    ...(toState ? { toState } : {}),
    ...extra,
  };
}

function makeConvention({ id, app, companyId, state, days, modified = false }) {
  const conventionId = ID(id);
  const student = STUDENTS[Number(app.studentId.slice(-1)) - 1];
  const createdAt = daysAgo(days);
  const studentActorId = app.studentId;
  const events = [
    createEvent(
      conventionId,
      "SUBMITTED",
      studentActorId,
      "ETU",
      "DRAFT",
      "SUBMITTED",
      createdAt,
    ),
  ];

  if (state === "SIGNED_STUDENT") {
    events.push(
      createEvent(
        conventionId,
        "SIGNED",
        studentActorId,
        "ETU",
        "SUBMITTED",
        "SIGNED_STUDENT",
        daysAgo(days - 1),
      ),
    );
  } else if (state === "APPROVED") {
    events.push(
      createEvent(
        conventionId,
        "SIGNED",
        studentActorId,
        "ETU",
        "SUBMITTED",
        "SIGNED_STUDENT",
        daysAgo(days - 1),
      ),
      createEvent(
        conventionId,
        "SIGNED",
        companyId,
        "ENT",
        "SIGNED_STUDENT",
        "SIGNED_COMPANY",
        daysAgo(days - 1.5),
      ),
      createEvent(
        conventionId,
        "APPROVED",
        ID(700),
        "RESP",
        "SIGNED_COMPANY",
        "APPROVED",
        daysAgo(days - 2),
      ),
    );
  } else if (modified) {
    // NOT IN API YET: MODIFIED is recorded for the seeded student-correction history.
    events.push(
      createEvent(
        conventionId,
        "MODIFIED",
        studentActorId,
        "ETU",
        "SUBMITTED",
        "DRAFT",
        daysAgo(days - 1),
      ),
    );
  }

  return {
    conventionId,
    studentId: app.studentId,
    companyId,
    offerId: app.offerId,
    etab: student.etab,
    state,
    shortRef: `PFE-${String(id).padStart(4, "0")}`,
    ...(state === "SIGNED_STUDENT"
      ? { currentActorId: companyId, stepSince: daysAgo(days - 1) }
      : {}),
    ...(state === "DRAFT"
      ? {
          currentActorId: modified
            ? `RESP#${student.etab}`
            : studentActorId,
          stepSince: daysAgo(days - 1),
        }
      : {}),
    ...(state === "APPROVED" ? { approvedAt: daysAgo(days - 2) } : {}),
    createdAt,
    events,
  };
}

function createStore(companyId) {
  const students = STUDENTS.map((student, index) => ({
    userId: ID(index + 1),
    ...student,
  }));
  const offers = OFFER_SEEDS.map((seed, index) => ({
    offerId: ID(100 + index),
    companyId,
    title: seed.title,
    description: seed.description,
    keywords: [...seed.keywords],
    skills: [...seed.skills],
    gouvernorat: seed.gouvernorat,
    durationWeeks: seed.durationWeeks,
    status: seed.status,
    similar: copy(seed.similar),
    createdAt: daysAgo(seed.createdDaysAgo),
    workMode: seed.workMode,
  }));
  offers.push({
    offerId: FOREIGN_OFFER_ID,
    companyId: OTHER_COMPANY_ID,
    title: "Offre d’une autre entreprise",
    description: "Offre témoin utilisée pour vérifier les contrôles de propriété.",
    keywords: [],
    skills: [],
    gouvernorat: "Tunis",
    durationWeeks: 12,
    status: "OPEN",
    similar: [],
    createdAt: daysAgo(2),
    // NOT IN API YET: workMode is a presentation-only offer enrichment.
    workMode: "ONSITE",
  });
  const applications = APP_SEEDS.map((seed) =>
    createApplication(seed, companyId, offers),
  );
  const confirmed = applications.filter((item) => item.status === "CONFIRMED");
  const conventions = [
    makeConvention({ id: 401, app: confirmed[0], companyId, state: "SIGNED_STUDENT", days: 14 }),
    makeConvention({ id: 402, app: confirmed[1], companyId, state: "APPROVED", days: 22 }),
    makeConvention({ id: 403, app: confirmed[2], companyId, state: "DRAFT", days: 9, modified: true }),
    makeConvention({ id: 404, app: confirmed[3], companyId, state: "APPROVED", days: 25 }),
  ];
  const approvedInterns = conventions.filter((item) => item.state === "APPROVED");
  const interns = approvedInterns.map((convention, index) => ({
    studentId: convention.studentId,
    conventionId: convention.conventionId,
    // NOT IN API YET: internship dates and expected weeks are mock tracking metadata.
    expectedWeeks:
      index === 0
        ? [currentIsoWeek(-2), currentIsoWeek(-1), currentIsoWeek()]
        : [
            currentIsoWeek(-4),
            currentIsoWeek(-3),
            currentIsoWeek(-2),
            currentIsoWeek(-1),
            currentIsoWeek(),
          ],
    startDate: daysAgo(index === 0 ? 14 : 28).slice(0, 10),
  }));
  const journals = [
    {
      studentId: interns[0].studentId,
      week: currentIsoWeek(-2),
      content: "Mise en place de l’environnement de développement et première revue des besoins.",
      submittedAt: daysAgo(12),
      validated: true,
      validatedBy: companyId,
      validatedAt: daysAgo(10),
      comment: "Bonne synthèse, poursuivre avec les tests.",
    },
    {
      studentId: interns[0].studentId,
      week: currentIsoWeek(-1),
      content: "Développement du premier écran et intégration des données de test.",
      submittedAt: daysAgo(5),
      validated: false,
    },
    {
      studentId: interns[1].studentId,
      week: currentIsoWeek(-4),
      content: "Analyse des données disponibles et préparation du prototype.",
      submittedAt: daysAgo(27),
      validated: true,
      validatedBy: companyId,
      validatedAt: daysAgo(25),
      comment: "Travail validé, penser à préciser les sources.",
    },
    {
      studentId: interns[1].studentId,
      week: currentIsoWeek(-3),
      content: "Comparaison des résultats et rédaction des premières observations.",
      submittedAt: daysAgo(20),
      validated: false,
    },
  ];
  const reports = [
    {
      studentId: interns[0].studentId,
      version: 2,
      sha256: "d".repeat(64),
      status: "UNDER_REVIEW",
      companyId,
      submittedAt: daysAgo(2),
    },
    {
      studentId: interns[1].studentId,
      version: 1,
      sha256: "e".repeat(64),
      status: "VALIDATED",
      companyId,
      companyDecision: "APPROVED",
      teacherDecision: "APPROVED",
      submittedAt: daysAgo(5),
    },
    {
      studentId: interns[0].studentId,
      version: 1,
      sha256: "f".repeat(64),
      status: "CHANGES_REQUESTED",
      companyId,
      companyDecision: "CHANGES_REQUESTED",
      companyComment: "Préciser la méthode d’évaluation et ajouter les limites.",
      submittedAt: daysAgo(3),
    },
  ];
  const notifications = [
    ["APPLICATION_STATUS", "Nouvelle candidature à examiner", "Une candidature a été déposée pour une offre publiée.", "APPLICATION", applications[0].offerId, false, 1],
    ["APPLICATION_STATUS", "Candidature consultée", "Une candidature a été ouverte depuis votre espace.", "APPLICATION", applications[1].offerId, false, 3],
    ["CONVENTION", "Convention en attente de signature", "Une convention nécessite votre signature.", "CONVENTION", conventions[0].conventionId, false, 5],
    ["REPORT", "Rapport à examiner", "Un rapport attend votre décision.", "REPORT", reports[0].studentId, false, 8],
    ["OFFER", "Offre publiée", "Une offre est visible dans l’espace étudiant.", "OFFER", offers[0].offerId, true, 12],
    ["JOURNAL", "Journal hebdomadaire à consulter", "Une entrée de journal attend votre validation.", "JOURNAL", interns[0].studentId, false, 16],
    ["APPLICATION_STATUS", "Candidature mise à jour", "Le statut d’une candidature a été actualisé.", "APPLICATION", applications[2].offerId, true, 22],
    ["CONVENTION", "Convention approuvée", "Une convention a été approuvée.", "CONVENTION", conventions[1].conventionId, true, 28],
    ["REPORT", "Modifications demandées", "Un rapport a été renvoyé avec des commentaires.", "REPORT", reports[2].studentId, false, 32],
    ["OFFER", "Offre clôturée", "Une offre n’accepte plus de nouvelles candidatures.", "OFFER", offers[3].offerId, true, 40],
    ["JOURNAL", "Journal manquant", "Une semaine de journal est en retard.", "JOURNAL", interns[1].studentId, false, 48],
    ["APPLICATION_STATUS", "Candidature confirmée", "Un stage a été confirmé.", "APPLICATION", applications[7].offerId, true, 56],
  ].map(([type, title, body, refType, refId, read, hours]) => ({
    id: `company-notification-${String(hours).padStart(2, "0")}`,
    createdAt: daysAgo(0, hours),
    type,
    title,
    body,
    refType,
    refId,
    read,
  }));

  return {
    students,
    offers,
    applications,
    conventions,
    interns,
    journals,
    reports,
    notifications,
  };
}

function currentCompanyId() {
  const companyId = getUser()?.userId;
  if (!companyId) {
    throw fail(401, "UNAUTHORIZED", "Votre session entreprise a expiré.");
  }
  return companyId;
}

function storeFor(companyId = currentCompanyId()) {
  if (!stores.has(companyId)) stores.set(companyId, createStore(companyId));
  return stores.get(companyId);
}

function optionalStore() {
  const companyId = getUser()?.userId;
  return companyId ? storeFor(companyId) : null;
}

function page(items, limit = 100, cursor = null) {
  const parsed = Number.parseInt(cursor || "0", 10);
  const start = Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
  const size = Number.isInteger(Number(limit)) && Number(limit) > 0 ? Number(limit) : 100;
  const end = start + size;
  return {
    items: copy(items.slice(start, end)),
    nextCursor: end < items.length ? String(end) : null,
  };
}

function ownOffers(store, companyId) {
  return store.offers
    .filter((offer) => offer.companyId === companyId)
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

function findOffer(store, offerId, companyId) {
  const offer = store.offers.find((item) => item.offerId === offerId);
  if (!offer) throw fail(404, "NOT_FOUND", "Cette offre est introuvable.");
  if (offer.companyId !== companyId)
    throw fail(403, "FORBIDDEN", "Vous ne pouvez pas gérer cette offre.");
  return offer;
}

function normalizeTag(value) {
  return String(value)
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim()
    .replace(/\s+/g, " ");
}

function normalizedTags(values, field) {
  if (!Array.isArray(values))
    throw fail(400, "VALIDATION_ERROR", `Le champ ${field} doit être une liste.`);
  const result = [...new Set(values.map(normalizeTag).filter(Boolean))];
  if (result.length > 10)
    throw fail(400, "VALIDATION_ERROR", "Dix éléments maximum par liste.");
  return result;
}

function validateOfferInput(input, { partial = false } = {}) {
  const allowed = new Set([
    "title",
    "description",
    "keywords",
    "skills",
    "gouvernorat",
    "durationWeeks",
    "status",
    "workMode",
  ]);
  const unknown = Object.keys(input).filter((key) => !allowed.has(key));
  if (unknown.length)
    throw fail(400, "VALIDATION_ERROR", "Le formulaire contient des champs inconnus.", { fields: unknown });
  const result = {};
  if (!partial || "title" in input) {
    const title = String(input.title ?? "").trim();
    if (!title || title.length > 200)
      throw fail(400, "VALIDATION_ERROR", "Le titre doit contenir de 1 à 200 caractères.", { fields: ["title"] });
    result.title = title;
  }
  if (!partial || "description" in input) {
    const description = String(input.description ?? "").trim();
    if (!description || description.length > 5000)
      throw fail(400, "VALIDATION_ERROR", "La description doit contenir de 1 à 5 000 caractères.", { fields: ["description"] });
    result.description = description;
  }
  if (!partial || "keywords" in input)
    result.keywords = normalizedTags(input.keywords ?? [], "keywords");
  if (!partial || "skills" in input)
    result.skills = normalizedTags(input.skills ?? [], "skills");
  if (!partial || "gouvernorat" in input) {
    if (!GOUVERNORATS.includes(input.gouvernorat))
      throw fail(400, "VALIDATION_ERROR", "Sélectionnez un gouvernorat valide.", { fields: ["gouvernorat"] });
    result.gouvernorat = input.gouvernorat;
  }
  if (!partial || "durationWeeks" in input) {
    const durationWeeks = Number(input.durationWeeks);
    if (!Number.isInteger(durationWeeks) || durationWeeks < 1)
      throw fail(400, "VALIDATION_ERROR", "La durée doit être un nombre entier d’au moins une semaine.", { fields: ["durationWeeks"] });
    result.durationWeeks = durationWeeks;
  }
  if ("workMode" in input) {
    if (!WORK_MODES.includes(input.workMode))
      throw fail(400, "VALIDATION_ERROR", "Sélectionnez un mode de travail valide.", { fields: ["workMode"] });
    // NOT IN API YET: workMode remains a local display enrichment.
    result.workMode = input.workMode;
  }
  if ("status" in input) {
    if (!OFFER_STATUSES.includes(input.status))
      throw fail(400, "VALIDATION_ERROR", "Sélectionnez un statut valide.", { fields: ["status"] });
    result.status = input.status;
  }
  return result;
}

function findSimilarSubjects(offer) {
  const terms = new Set([...offer.skills, ...offer.keywords].map(normalizeTag));
  const archived = [
    { subjectId: "SUJET-ARCH-01", terms: ["react", "javascript", "frontend", "interface"] },
    { subjectId: "SUJET-ARCH-02", terms: ["python", "data", "analyse", "sql"] },
    { subjectId: "SUJET-ARCH-03", terms: ["iot", "embarque", "capteurs", "c"] },
  ];
  return archived
    .map((subject) => {
      const overlap = subject.terms.filter((term) => terms.has(normalizeTag(term))).length;
      return { subjectId: subject.subjectId, score: overlap / subject.terms.length };
    })
    .filter((subject) => subject.score >= 0.5)
    .sort((a, b) => b.score - a.score);
}

function studentFor(store, studentId) {
  return store.students.find((student) => student.userId === studentId);
}

function studentName(store, studentId) {
  const student = studentFor(store, studentId);
  return student ? `${student.firstName} ${student.lastName}` : "Étudiant";
}

function offerFor(store, offerId) {
  return store.offers.find((offer) => offer.offerId === offerId);
}

function enrichApplication(store, application) {
  return {
    ...application,
    // NOT IN API YET: these values are joined from the mocked student and offer records.
    studentName: studentName(store, application.studentId),
    offerTitle: offerFor(store, application.offerId)?.title || "Offre indisponible",
  };
}

function enrichReport(store, report) {
  const intern = store.interns.find((item) => item.studentId === report.studentId);
  const convention = intern
    ? store.conventions.find(
        (item) => item.conventionId === intern.conventionId,
      )
    : null;
  const offer = convention ? offerFor(store, convention.offerId) : null;
  return {
    ...report,
    // NOT IN API YET: company list rows join student and offer details.
    studentName: studentName(store, report.studentId),
    offerTitle: offer?.title || "Offre indisponible",
    // NOT IN API YET: the API does not expose a report title.
    reportTitle: report.reportTitle || `Rapport de stage — ${offer?.title || "Stage"}`,
  };
}

function findCompanyIntern(store, companyId, studentId) {
  const intern = store.interns.find((item) => item.studentId === studentId);
  const convention = intern
    ? store.conventions.find(
        (item) =>
          item.conventionId === intern.conventionId &&
          item.companyId === companyId &&
          item.state === "APPROVED",
      )
    : null;
  if (!intern || !convention)
    throw fail(403, "FORBIDDEN", "Ce stagiaire ne fait pas partie de votre entreprise.");
  return { intern, convention };
}

function latestReportsForCompany(store, companyId) {
  const internIds = new Set(
    store.interns
      .filter((intern) => {
        const convention = store.conventions.find(
          (item) => item.conventionId === intern.conventionId,
        );
        return convention?.companyId === companyId && convention.state === "APPROVED";
      })
      .map((intern) => intern.studentId),
  );
  const latest = new Map();
  store.reports
    .filter(
      (report) => report.companyId === companyId && internIds.has(report.studentId),
    )
    .sort((a, b) => Number(b.version) - Number(a.version))
    .forEach((report) => {
      if (!latest.has(report.studentId)) latest.set(report.studentId, report);
    });
  return [...latest.values()].sort((a, b) =>
    b.submittedAt.localeCompare(a.submittedAt),
  );
}

function reportStatus(companyDecision, teacherDecision) {
  if (
    companyDecision === "CHANGES_REQUESTED" ||
    teacherDecision === "CHANGES_REQUESTED"
  )
    return "CHANGES_REQUESTED";
  if (companyDecision === "APPROVED" && teacherDecision === "APPROVED")
    return "VALIDATED";
  return "UNDER_REVIEW";
}

function validateReportDecision(decision, comment) {
  if (!["APPROVED", "CHANGES_REQUESTED"].includes(decision))
    throw fail(400, "VALIDATION_ERROR", "La décision est invalide.");
  const value = String(comment ?? "");
  if (value.length > 2000)
    throw fail(400, "VALIDATION_ERROR", "Le commentaire ne peut pas dépasser 2000 caractères.");
  if (decision === "CHANGES_REQUESTED" && !value.trim())
    throw fail(400, "VALIDATION_ERROR", "Un commentaire est obligatoire pour demander des modifications.");
  return value.trim();
}

export async function getMe() {
  let user;
  if (REAL.me) {
    user = assertCompanyUser(await api("/v1/me"));
    syncCompanySession(user);
  } else {
    await wait(null);
    user = getUser() || {};
  }
  const userId = user.userId || getUser()?.userId;
  return { ...user, ...readCompanyProfileExtras(userId) };
}

export async function updateMe(partial = {}) {
  const allowedFields = ["firstName", "lastName", "companyName"];
  const apiFields = Object.fromEntries(
    allowedFields
      .filter((field) => partial[field] !== undefined)
      .map((field) => [field, partial[field]]),
  );
  const localFields = Object.fromEntries(
    Object.entries(partial).filter(([field]) => PROFILE_EXTRA_KEYS.includes(field)),
  );
  const unknownFields = Object.keys(partial).filter(
    (field) => !allowedFields.includes(field) && !PROFILE_EXTRA_KEYS.includes(field),
  );
  if (unknownFields.length) {
    throw fail(400, "VALIDATION_ERROR", `Champ non pris en charge : ${unknownFields[0]}.`);
  }

  let user;
  if (REAL.me) {
    user = Object.keys(apiFields).length
      ? assertCompanyUser(await api("/v1/me", { method: "PUT", body: apiFields }))
      : getUser() || {};
  } else {
    await wait(null);
    user = { ...(getUser() || {}), ...apiFields };
  }
  if (Object.keys(apiFields).length) syncCompanySession(user);
  const userId = user.userId || getUser()?.userId;
  const extras = Object.keys(localFields).length
    ? saveCompanyProfileExtras(userId, localFields)
    : readCompanyProfileExtras(userId);
  return { ...user, ...extras };
}

async function mockListMyOffers({ status, limit = 5, cursor = null } = {}) {
  const companyId = currentCompanyId();
  const store = storeFor(companyId);
  const offers = ownOffers(store, companyId).filter((offer) => !status || offer.status === status);
  return wait(page(offers, limit, cursor));
}

export async function listMyOffers({ status, limit = 5, cursor = null } = {}) {
  if (!REAL.offers) return mockListMyOffers({ status, limit, cursor });
  const query = new URLSearchParams();
  query.set("mine", "true");
  if (limit) query.set("limit", String(limit));
  if (cursor) query.set("cursor", cursor);
  const result = await api(`/v1/offers?${query}`);
  const items = (result.items || []).map(adaptCompanyOffer);
  return {
    items: status ? items.filter((offer) => offer.status === status) : items,
    nextCursor: result.nextCursor ?? null,
  };
}

async function mockGetOffer(offerId) {
  const companyId = currentCompanyId();
  const store = storeFor(companyId);
  const offer = findOffer(store, offerId, companyId);
  return wait(copy(offer));
}

export async function getOffer(offerId) {
  if (!REAL.offers) return mockGetOffer(offerId);
  const companyId = currentCompanyId();
  const offer = await api(`/v1/offers/${encodeURIComponent(offerId)}`);
  if (offer.companyId !== companyId)
    throw fail(403, "FORBIDDEN", "Vous ne pouvez pas consulter cette offre.");
  return adaptCompanyOffer(offer);
}

async function mockCreateOffer(payload) {
  const companyId = currentCompanyId();
  const offer = validateOfferInput(payload);
  const similar = findSimilarSubjects(offer);
  const created = {
    offerId: createId(),
    companyId,
    ...offer,
    status: "OPEN",
    similar,
    createdAt: new Date().toISOString(),
  };
  storeFor(companyId).offers.push(created);
  return wait(copy(created));
}

export async function createOffer(payload) {
  if (!REAL.offers) return mockCreateOffer(payload);
  const offer = validateOfferInput(payload);
  const request = {
    title: offer.title,
    description: offer.description,
    keywords: offer.keywords,
    skills: offer.skills,
    gouvernorat: offer.gouvernorat,
    durationWeeks: offer.durationWeeks,
  };
  const created = await api("/v1/offers", { method: "POST", body: request });
  if (offer.workMode) saveOfferExtras(created.offerId, { workMode: offer.workMode });
  return adaptCompanyOffer(created);
}

const STATUS_TRANSITIONS = {
  OPEN: ["CLOSED", "FILLED"],
  CLOSED: ["OPEN"],
  FILLED: [],
};

async function mockUpdateOffer(offerId, patch) {
  const companyId = currentCompanyId();
  const next = validateOfferInput(patch, { partial: true });
  if (!Object.keys(next).length)
    throw fail(400, "VALIDATION_ERROR", "Aucune modification à enregistrer.");
  const store = storeFor(companyId);
  const current = findOffer(store, offerId, companyId);
  if (
    Object.keys(next).some((field) => field !== "status") &&
    !["OPEN", "CLOSED"].includes(current.status)
  ) {
    throw fail(409, "CONFLICT", "Une offre pourvue ne peut plus être modifiée.");
  }
  if (
    next.status &&
    !STATUS_TRANSITIONS[current.status]?.includes(next.status)
  ) {
    throw fail(409, "CONFLICT", "Cette transition de statut n’est pas autorisée.", {
      from: current.status,
      to: next.status,
    });
  }
  Object.assign(current, next);
  notifyCompanyDataChanged();
  return wait(copy(current));
}

export async function updateOffer(offerId, patch) {
  if (!REAL.offers) return mockUpdateOffer(offerId, patch);
  const next = validateOfferInput(patch, { partial: true });
  const apiFields = Object.fromEntries(
    Object.entries(next).filter(([field]) => field !== "workMode"),
  );
  if (!Object.keys(apiFields).length && !("workMode" in next))
    throw fail(400, "VALIDATION_ERROR", "Aucune modification à enregistrer.");
  if (Object.keys(apiFields).length) {
    const updated = await api(`/v1/offers/${encodeURIComponent(offerId)}`, {
      method: "PATCH",
      body: apiFields,
    });
    if (next.workMode) saveOfferExtras(offerId, { workMode: next.workMode });
    return adaptCompanyOffer(updated);
  }
  const current = await getOffer(offerId);
  saveOfferExtras(offerId, { workMode: next.workMode });
  return adaptCompanyOffer(current);
}

export function getMyOfferStats() {
  const store = REAL.offers ? null : optionalStore();
  const companyId = getUser()?.userId;
  const offers = REAL.offers
    ? [...companyOfferCache.values()]
    : store && companyId
      ? ownOffers(store, companyId)
      : [];
  return {
    total: offers.length,
    open: offers.filter((offer) => offer.status === "OPEN").length,
    filled: offers.filter((offer) => offer.status === "FILLED").length,
    closed: offers.filter((offer) => offer.status === "CLOSED").length,
  };
}

function mockGetOfferApplicationCounts() {
  const store = optionalStore();
  if (!store) return {};
  const companyId = getUser()?.userId;
  const counts = {};
  for (const application of store.applications.filter(
    (item) => item.companyId === companyId,
  )) {
    counts[application.offerId] = (counts[application.offerId] || 0) + 1;
  }
  return counts;
}

export function getOfferApplicationCounts() {
  return REAL.applications
    ? getLoadedOfferApplicationCounts()
    : mockGetOfferApplicationCounts();
}

export function getOfferApplicationStatusCounts(offerId) {
  if (REAL.applications) {
    if (offerId) {
      const cached = offerApplicationsCache.get(offerId);
      return cached?.loaded
        ? countApplicationStatuses([...cached.items.values()])
        : null;
    }
    const loaded = [...offerApplicationsCache.values()]
      .filter((cache) => cache.loaded)
      .flatMap((cache) => [...cache.items.values()]);
    return loaded.length || [...offerApplicationsCache.values()].some((cache) => cache.loaded)
      ? countApplicationStatuses(loaded)
      : null;
  }
  const store = optionalStore();
  const companyId = getUser()?.userId;
  const applications =
    store?.applications.filter(
      (application) =>
        application.companyId === companyId &&
        (!offerId || application.offerId === offerId),
    ) || [];
  return countApplicationStatuses(applications);
}

export function getCompanyApplicationStatusCounts() {
  return getOfferApplicationStatusCounts();
}

async function mockListOfferApplications(
  offerId,
  { limit = 100, cursor = null } = {},
) {
  const companyId = currentCompanyId();
  const store = storeFor(companyId);
  findOffer(store, offerId, companyId);
  const now = new Date().toISOString();
  let changed = false;
  for (const application of store.applications) {
    if (
      application.companyId === companyId &&
      application.offerId === offerId &&
      application.status === "PENDING"
    ) {
      application.status = "VIEWED";
      application.viewedAt = now;
      application.updatedAt = now;
      changed = true;
    }
  }
  if (changed) notifyCompanyDataChanged();

  const items = store.applications
    .filter(
      (application) =>
        application.companyId === companyId &&
        application.offerId === offerId,
    )
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
    .map((application) => {
      const student = studentFor(store, application.studentId);
      return {
        ...enrichApplication(store, application),
        // NOT IN API YET: these values are joined from the mocked student record.
        specialty: student?.specialty || "",
        institution: student?.etab || "",
        skills: [...(student?.skills || [])],
        gouvernorat: student?.gouvernorat || "",
        cvAvailable: false,
      };
    });
  return wait(page(items, limit, cursor));
}

export async function listOfferApplications(
    offerId,
    { limit = 100, cursor = null, refresh = false } = {},
) {
    if (!REAL.applications) return mockListOfferApplications(offerId, { limit, cursor });

    if (refresh && !cursor) offerApplicationsCache.delete(offerId);
    const cached = offerApplicationsCache.get(offerId);
    if (cached?.loaded && !cursor) {
      return { items: [...cached.items.values()], nextCursor: null };
    }

    const query = new URLSearchParams();
    if (limit) query.set("limit", String(limit));
    if (cursor) query.set("cursor", cursor);
    const suffix = query.size ? `?${query}` : "";
    const result = await api(
      `/v1/offers/${encodeURIComponent(offerId)}/applications${suffix}`,
    );
    const cache = cached || { items: new Map(), loaded: false };
    for (const application of result.items || []) {
      cache.items.set(
        application.studentId,
        adaptCompanyApplication(application),
      );
    }
    cache.loaded = !result.nextCursor;
    offerApplicationsCache.set(offerId, cache);
    if (cache.loaded) notifyCompanyApplicationsChanged();
    return {
      items: (result.items || []).map(adaptCompanyApplication),
      nextCursor: result.nextCursor ?? null,
    };
}

export function getLoadedOfferApplications(offerId) {
    const cache = offerApplicationsCache.get(offerId);
    return cache?.loaded ? [...cache.items.values()] : null;
}

export async function getCandidateProfile(offerId, studentId) {
  if (!REAL.applications)
    throw fail(
      501,
      "NOT_IMPLEMENTED",
      "Le profil du candidat nécessite l’API réelle.",
    );
  currentCompanyId();
  return api(
    `/v1/applications/${encodeURIComponent(offerId)}/${encodeURIComponent(studentId)}/profile`,
  );
}

export async function getCandidateCvUrl(offerId, studentId) {
  if (!REAL.applications)
    throw fail(
      501,
      "NOT_IMPLEMENTED",
      "Le téléchargement du CV nécessite l’API réelle.",
    );
  currentCompanyId();
  return api(
    `/v1/applications/${encodeURIComponent(offerId)}/${encodeURIComponent(studentId)}/cv-url`,
  );
}

const COMPANY_ACTION_TARGETS = {
  in_progress: {
    status: "IN_PROGRESS",
    allowedFrom: ["PENDING", "VIEWED"],
  },
  accept: {
    status: "ACCEPTED",
    allowedFrom: ["PENDING", "VIEWED", "IN_PROGRESS"],
  },
  reject: {
    status: "REJECTED",
    allowedFrom: ["PENDING", "VIEWED", "IN_PROGRESS", "ACCEPTED"],
  },
};

async function mockActOnApplication(offerId, studentId, action) {
  const companyId = currentCompanyId();
  if (["confirm", "decline", "withdraw"].includes(action)) {
    throw fail(403, "FORBIDDEN", "Cette action est réservée à l’étudiant.");
  }
  const transition = COMPANY_ACTION_TARGETS[action];
  if (!transition) {
    throw fail(400, "VALIDATION_ERROR", "Cette action de candidature est inconnue.");
  }

  const store = storeFor(companyId);
  findOffer(store, offerId, companyId);
  const application = store.applications.find(
    (item) => item.offerId === offerId && item.studentId === studentId,
  );
  if (!application) {
    throw fail(404, "NOT_FOUND", "Cette candidature est introuvable.");
  }
  if (application.companyId !== companyId) {
    throw fail(403, "FORBIDDEN", "Vous ne pouvez pas gérer cette candidature.");
  }
  if (!transition.allowedFrom.includes(application.status)) {
    throw fail(409, "CONFLICT", "Cette transition de candidature n’est pas autorisée.", {
      from: application.status,
      action,
    });
  }

  application.status = transition.status;
  application.updatedAt = new Date().toISOString();
  notifyCompanyDataChanged();
  return wait(enrichApplication(store, application));
}

export async function actOnApplication(offerId, studentId, action) {
  if (["confirm", "decline", "withdraw"].includes(action)) {
    throw fail(403, "FORBIDDEN", "Cette action est réservée à l’étudiant.");
  }
  if (!COMPANY_ACTION_TARGETS[action]) {
    throw fail(400, "VALIDATION_ERROR", "Cette action de candidature est inconnue.");
  }
  if (!REAL.applications) return mockActOnApplication(offerId, studentId, action);

  const updated = await api(
    `/v1/applications/${encodeURIComponent(offerId)}/${encodeURIComponent(studentId)}`,
    { method: "PATCH", body: { action } },
  );
  const cache = offerApplicationsCache.get(offerId);
  if (cache?.items.has(studentId)) {
    cache.items.set(studentId, adaptCompanyApplication(updated));
  }
  notifyCompanyApplicationsChanged();
  return adaptCompanyApplication(updated);
}

async function mockListCompanyApplications({
  status,
  offerId,
  limit = 100,
  cursor = null,
} = {}) {
  const companyId = currentCompanyId();
  const store = storeFor(companyId);
  const items = store.applications
    .filter(
      (application) =>
        application.companyId === companyId &&
        (!status || application.status === status) &&
        (!offerId || application.offerId === offerId),
    )
    .sort((a, b) => b.createdAt.localeCompare(a.createdAt))
    .map((application) => enrichApplication(store, application));
  return wait(page(items, limit, cursor));
}

export async function listCompanyApplications(options = {}) {
  if (!REAL.applications) return mockListCompanyApplications(options);
  const { status, offerId, limit = 100, cursor = null } = options;
  const items = [...offerApplicationsCache.entries()]
    .filter(([id, cache]) => cache.loaded && (!offerId || id === offerId))
    .flatMap(([, cache]) => [...cache.items.values()])
    .filter((application) => !status || application.status === status)
    .sort((left, right) => right.createdAt.localeCompare(left.createdAt));
  return page(items, limit, cursor);
}

export async function listMyConventions({ state, limit = 100, cursor = null } = {}) {
  if (REAL.conventions) {
    currentCompanyId();
    const result = await listRealConventions({ limit, cursor });
    return {
      items: state
        ? result.items.filter((convention) => convention.state === state)
        : result.items,
      nextCursor: result.nextCursor ?? null,
    };
  }
  const items = (await listMockConventions())
    .filter((convention) => !state || convention.state === state)
    .sort((left, right) => right.createdAt.localeCompare(left.createdAt))
    .map(toConventionView);
  return wait(page(items, limit, cursor));
}

export async function listConventions(options = {}) {
  return listMyConventions(options);
}

export async function getConvention(conventionId) {
  if (REAL.conventions) {
    currentCompanyId();
    return getRealConvention(conventionId);
  }
  return wait(toConventionView(await getMockConvention(conventionId)));
}

export async function saveCompanyConventionFields(conventionId, values) {
  if (REAL.conventions) {
    currentCompanyId();
    const updated = await saveRealConventionFields(conventionId, values);
    notifyCompanyDataChanged();
    return updated;
  }
  const updated = await saveFields(conventionId, values);
  notifyCompanyDataChanged();
  return wait(toConventionView(updated));
}

export async function requestCompanyConventionModification(conventionId) {
  if (REAL.conventions) {
    currentCompanyId();
    const updated = await requestRealModification(conventionId);
    notifyCompanyDataChanged();
    return updated;
  }
  const updated = await requestModification(conventionId);
  notifyCompanyDataChanged();
  return wait(toConventionView(updated));
}

export async function signConvention(conventionId) {
  if (REAL.conventions) {
    currentCompanyId();
    const updated = await signRealConvention(conventionId);
    notifyCompanyDataChanged();
    return updated;
  }
  const updated = await signMockConvention(conventionId);
  notifyCompanyDataChanged();
  return wait(toConventionView(updated));
}

export async function rejectConvention(conventionId, { reason } = {}) {
  const normalizedReason = String(reason ?? "").trim();
  if (!normalizedReason || normalizedReason.length > 1000)
    throw fail(
      400,
      "VALIDATION_ERROR",
      "Le motif doit contenir de 1 à 1 000 caractères.",
      { fields: ["reason"] },
    );
  if (REAL.conventions) {
    currentCompanyId();
    const updated = await rejectRealConvention(conventionId, normalizedReason);
    notifyCompanyDataChanged();
    return updated;
  }
  const updated = await rejectMockConvention(conventionId, {
    reason: normalizedReason,
  });
  notifyCompanyDataChanged();
  return wait(toConventionView(updated));
}

function createPdfDataUrl(lines) {
  const safeLines = lines
    .map((line) =>
      String(line)
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .replace(/[^\x20-\x7E]/g, "?")
        .replace(/[\\()]/g, "\\$&"),
    )
    .slice(0, 7);
  const textStream = [
    "BT",
    "/F1 12 Tf",
    "50 760 Td",
    ...safeLines.flatMap((line, index) => [
      index ? "0 -18 Td" : "",
      `(${line}) Tj`,
    ]),
    "ET",
  ]
    .filter(Boolean)
    .join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
    `<< /Length ${textStream.length} >>\nstream\n${textStream}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let pdf = "%PDF-1.4\n";
  const offsets = [];
  objects.forEach((object, index) => {
    offsets.push(pdf.length);
    pdf += `${index + 1} 0 obj\n${object}\nendobj\n`;
  });
  const crossReferenceOffset = pdf.length;
  pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  offsets.forEach((offset) => {
    pdf += `${String(offset).padStart(10, "0")} 00000 n \n`;
  });
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${crossReferenceOffset}\n%%EOF`;
  return `data:application/pdf;charset=utf-8,${encodeURIComponent(pdf)}`;
}

export async function getConventionPdfUrl(conventionId) {
  if (REAL.conventions) {
    currentCompanyId();
    return getRealPdfUrl(conventionId);
  }
  const convention = await getConvention(conventionId);
  const url = createPdfDataUrl([
    "CONVENTION DE STAGE PFE",
    convention.shortRef,
    ...String(convention.renderedText || "").split(/\r?\n/).slice(0, 4),
    `Empreinte : ${convention.frozenHash || convention.documentHash || ""}`,
  ]);
  return wait({
    url,
    expiresIn: 300,
  });
}

export async function simulateConventionApproval(conventionId) {
  const convention = await getConvention(conventionId);
  if (convention.state !== "APPROVED") {
    throw fail(
      409,
      "NOT_YOUR_TURN",
      "L’approbation doit être signée depuis l’espace responsable.",
    );
  }
  return convention;
}

export async function simulateStudentConventionModification(
  conventionId,
  renderedText,
) {
  void renderedText;
  const updated = await requestModification(
    conventionId,
    "Modification demandée depuis l’espace entreprise.",
  );
  notifyCompanyDataChanged();
  return wait(toConventionView(updated));
}

export async function listMyReports({ limit = 100, cursor = null } = {}) {
  return listRealReports({ scope: "all", limit, cursor });
}

async function loadCompanyInternJournalOverview() {
  const companyId = currentCompanyId();
  const conventions = [];
  let cursor = null;
  do {
    const result = await listMyConventions({
      state: "APPROVED",
      limit: 100,
      cursor,
    });
    conventions.push(...result.items);
    cursor = result.nextCursor || null;
  } while (cursor);

  if (conventions.some((convention) => !convention.studentId))
    throw fail(
      502,
      "UPSTREAM_ERROR",
      "Une convention approuvée ne contient pas l’identifiant du stagiaire.",
    );
  const uniqueConventions = [
    ...new Map(
      conventions
        .map((convention) => [convention.studentId, convention]),
    ).values(),
  ];
  const interns = new Array(uniqueConventions.length);
  let nextIndex = 0;
  const workers = Array.from(
    { length: Math.min(3, uniqueConventions.length) },
    async () => {
      while (nextIndex < uniqueConventions.length) {
        const index = nextIndex++;
        const convention = uniqueConventions[index];
        const detail = await getRealConvention(convention.conventionId);
        if (
          !detail ||
          detail.state !== "APPROVED" ||
          detail.companyId !== companyId
        )
          throw fail(
            409,
            "CONFLICT",
            "La convention du stagiaire n’est plus approuvée.",
          );
        const journalPage = await listRealStudentJournals(
          convention.studentId,
          { limit: 100 },
        );
        const journals = journalPage.items;
        const periodValues = {
          internshipStartDate: detail.values?.internshipStartDate,
          internshipEndDate: detail.values?.internshipEndDate,
        };
        interns[index] = {
          ...convention,
          periodValues,
          journals,
          journalHasMore: Boolean(journalPage.nextCursor),
          toValidateCount: journals.filter(
            (entry) => entry.state === "SUBMITTED",
          ).length,
          validatedCount: journals.filter(
            (entry) => entry.state === "VALIDATED",
          ).length,
          waitingCount: journals.filter(
            (entry) => entry.state === "CHANGES_REQUESTED",
          ).length,
        };
      }
    },
  );
  await Promise.all(workers);
  return interns;
}

function getCompanyInternJournalOverview() {
  if (!companyJournalOverviewPromise)
    companyJournalOverviewPromise = loadCompanyInternJournalOverview();
  const request = companyJournalOverviewPromise;
  return request.finally(() => {
    if (companyJournalOverviewPromise === request)
      companyJournalOverviewPromise = null;
  });
}

export async function listMyInterns({ limit = 100, cursor = null } = {}) {
  if (REAL.journals) {
    return page(await getCompanyInternJournalOverview(), limit, cursor);
  }
  const { ensureMockJournalEntry, listMockJournalEntries } = await import(
    "./mock/journalStore"
  );
  const companyId = currentCompanyId();
  const store = storeFor(companyId);
  const items = store.interns.flatMap((intern) => {
    const convention = store.conventions.find(
      (item) =>
        item.conventionId === intern.conventionId &&
        item.companyId === companyId &&
        item.state === "APPROVED",
    );
    if (!convention) return [];
    const student = studentFor(store, intern.studentId);
    const localJournals = store.journals.filter(
      (entry) => entry.studentId === intern.studentId,
    );
    localJournals.forEach((entry) => ensureMockJournalEntry(entry));
    const journals = listMockJournalEntries(intern.studentId);
    const expectedWeeks = [...(intern.expectedWeeks || [])];
    const submittedWeeks = new Set(journals.map((entry) => entry.week));
    const currentWeek = currentIsoWeek();
    return [{
      ...intern,
      expectedWeeks,
      // NOT IN API YET: late and draft states are derived from expected weeks.
      lateWeeks: expectedWeeks.filter(
        (week) => week < currentWeek && !submittedWeeks.has(week),
      ),
      // NOT IN API YET: counts and display details enrich the approved intern.
      validatedCount: journals.filter((entry) => entry.validated || entry.state === "VALIDATED").length,
      toValidateCount: journals.filter((entry) =>
        (entry.state || (entry.validated ? "VALIDATED" : "SUBMITTED")) === "SUBMITTED",
      ).length,
      waitingCount: journals.filter((entry) => entry.state === "CHANGES_REQUESTED").length,
      journalHasMore: false,
      totalWeeks: expectedWeeks.length,
      studentName: studentName(store, intern.studentId),
      offerTitle: offerFor(store, convention.offerId)?.title || "Offre indisponible",
      etab: student?.etab || convention.etab,
      periodValues: {
        internshipStartDate: convention.values?.internshipStartDate,
        internshipEndDate: convention.values?.internshipEndDate,
      },
      journals,
      student: copy(student),
      convention: copy(convention),
    }];
  });
  return wait(page(items, limit, cursor));
}

export async function listAllMyInterns() {
  if (REAL.journals) return getCompanyInternJournalOverview();
  const items = [];
  let cursor = null;
  do {
    const result = await listMyInterns({ limit: 100, cursor });
    items.push(...result.items);
    cursor = result.nextCursor || null;
  } while (cursor);
  return items;
}

export async function getCompanyInternJournalData(studentId) {
  if (REAL.journals) {
    const intern = (await getCompanyInternJournalOverview()).find(
      (item) => item.studentId === studentId,
    );
    if (!intern)
      throw fail(
        403,
        "FORBIDDEN",
        "Ce stagiaire ne fait pas partie des stagiaires de votre entreprise.",
      );
    return intern;
  }
  const { items } = await listMyInterns({ limit: Number.MAX_SAFE_INTEGER });
  const intern = items.find((item) => item.studentId === studentId);
  if (!intern)
    throw fail(
      403,
      "FORBIDDEN",
      "Ce stagiaire ne fait pas partie des stagiaires de votre entreprise.",
    );
  return intern;
}

export async function listCompanyJournals({ studentId, limit = 100, cursor = null } = {}) {
  if (REAL.journals) {
    const interns = await getCompanyInternJournalOverview();
    if (studentId && !interns.some((intern) => intern.studentId === studentId))
      throw fail(
        403,
        "FORBIDDEN",
        "Ce stagiaire ne fait pas partie des stagiaires de votre entreprise.",
      );
    const items = interns
      .filter((intern) => !studentId || intern.studentId === studentId)
      .flatMap((intern) => intern.journals)
      .sort((left, right) =>
        right.submittedAt.localeCompare(left.submittedAt),
      );
    return page(items, limit, cursor);
  }
  const companyId = currentCompanyId();
  const store = storeFor(companyId);
  if (studentId) findCompanyIntern(store, companyId, studentId);
  const internIds = new Set(
    store.interns
      .filter((intern) => {
        const convention = store.conventions.find(
          (item) => item.conventionId === intern.conventionId,
        );
        return convention?.companyId === companyId && convention.state === "APPROVED";
      })
      .map((intern) => intern.studentId),
  );
  const items = store.journals
    .filter(
      (entry) =>
        internIds.has(entry.studentId) &&
        (!studentId || entry.studentId === studentId),
    )
    .sort((a, b) => b.submittedAt.localeCompare(a.submittedAt))
    .map((entry) => ({
      ...entry,
      // NOT IN API YET: studentName is joined for company-facing journal rows.
      studentName: studentName(store, entry.studentId),
    }));
  return wait(page(items, limit, cursor));
}

export async function listStudentJournals(
  studentId,
  { limit = 100, cursor = null } = {},
) {
  const companyId = currentCompanyId();
  if (REAL.journals)
    return listRealStudentJournals(studentId, { limit, cursor });
  const { ensureMockJournalEntry, listMockJournalEntries } = await import(
    "./mock/journalStore"
  );
  const store = storeFor(companyId);
  findCompanyIntern(store, companyId, studentId);
  const existing = store.journals.filter((entry) => entry.studentId === studentId);
  existing.forEach((entry) => ensureMockJournalEntry(entry));
  const items = listMockJournalEntries(studentId);
  return wait(page(items, limit, cursor));
}

export async function validateJournalEntry(
  studentId,
  week,
  comment = "",
) {
  const companyId = currentCompanyId();
  if (REAL.journals) {
    const result = await validateRealJournalEntry(studentId, week, comment);
    notifyCompanyDataChanged();
    return result;
  }
  const {
    ensureMockJournalEntry,
    validateMockJournalEntry,
  } = await import("./mock/journalStore");
  const store = storeFor(companyId);
  findCompanyIntern(store, companyId, studentId);
  const existing = store.journals.find((item) => item.studentId === studentId && item.week === week);
  if (existing) ensureMockJournalEntry(existing);
  const entry = validateMockJournalEntry(
    studentId,
    week,
    String(comment ?? ""),
    companyId,
  );
  notifyCompanyDataChanged();
  window.dispatchEvent(new Event("pfe:mock-journals-changed"));
  return wait(copy(entry));
}

export async function requestJournalChanges(
  studentId,
  week,
  comment = "",
) {
  const companyId = currentCompanyId();
  if (REAL.journals) {
    const result = await requestRealJournalChanges(
      studentId,
      week,
      comment,
    );
    notifyCompanyDataChanged();
    return result;
  }
  const {
    ensureMockJournalEntry,
    requestMockJournalChanges,
  } = await import("./mock/journalStore");
  const store = storeFor(companyId);
  findCompanyIntern(store, companyId, studentId);
  const existing = store.journals.find((item) => item.studentId === studentId && item.week === week);
  if (existing) ensureMockJournalEntry(existing);
  const companyName = getUser()?.companyName || "L’entreprise";
  const entry = requestMockJournalChanges(
    studentId,
    week,
    String(comment ?? ""),
    companyName,
  );
  notifyCompanyDataChanged();
  window.dispatchEvent(new Event("pfe:mock-journals-changed"));
  return wait(copy(entry));
}

export async function listReportsForReview({ limit = 100, cursor = null } = {}) {
  return listRealReports({ scope: "pending", limit, cursor });
}

export async function getReportPdfUrl(studentId, version) {
  return getRealReportPdfUrl(studentId, version);
}

export async function reviewReport(
  studentId,
  version,
  { decision, comment = "" } = {},
) {
  return reviewRealReport(studentId, version, { decision, comment });
}

export async function listCompanyNotifications({ limit = 100, cursor = null } = {}) {
  if (REAL.notifications) {
    return listRealNotifications({ limit, cursor });
  }
  const { listMockJournalNotifications } = await import("./mock/journalStore");
  const store = storeFor();
  const shared = listMockJournalNotifications("COMPANY");
  const items = [...shared, ...store.notifications.filter((item) =>
    !shared.some((sharedItem) => sharedItem.id === item.id),
  )].sort((a, b) =>
    b.createdAt.localeCompare(a.createdAt),
  );
  return wait(page(items, limit, cursor));
}

export async function markCompanyNotificationRead(id) {
  if (REAL.notifications) {
    return markRealNotificationRead(id);
  }
  const { markMockJournalNotificationRead } = await import(
    "./mock/journalStore"
  );
  const store = storeFor();
  const shared = markMockJournalNotificationRead(id);
  if (shared) return wait(copy(shared));
  const notification = store.notifications.find((item) => item.id === id);
  if (!notification)
    throw fail(404, "NOT_FOUND", "Cette notification n’existe plus.");
  notification.read = true;
  return wait(copy(notification));
}

export async function markAllCompanyNotificationsRead() {
  if (REAL.notifications) {
    return markAllRealNotificationsRead();
  }
  const store = storeFor();
  store.notifications.forEach((notification) => {
    notification.read = true;
  });
  return wait({ updated: store.notifications.length });
}

export async function markAllNotificationsRead() {
  return markAllCompanyNotificationsRead();
}

export function getCompanyConventionsToSignCount() {
  const user = getUser();
  // NOT IN API YET: demo company accounts share the C1 convention identity.
  return getCompanyConventionActionCount(
    user?.role === "ENT" ? "C1" : user?.userId,
  );
}

export async function getCompanyReportsToReviewCount() {
  return getPendingReportCount();
}

export function getCompanyUnreadNotificationsCount() {
  const store = optionalStore();
  return store?.notifications.filter((notification) => !notification.read).length || 0;
}

export const COMPANY_OFFER_FILTERS = [
  { value: "OPEN", label: "Ouvertes" },
  { value: "CLOSED", label: "Clôturées" },
  { value: "FILLED", label: "Pourvues" },
];
export const COMPANY_GOUVERNORATS = GOUVERNORATS;
export const COMPANY_WORK_MODES = WORK_MODES;
export const COMPANY_APPLICATION_STATUSES = APPLICATION_STATUSES;
