const STORAGE_KEY = "pfe-mock-journals";

function copy(value) {
  return value == null ? value : JSON.parse(JSON.stringify(value));
}

function isoWeek(date = new Date()) {
  const utc = new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()));
  const day = utc.getUTCDay() || 7;
  utc.setUTCDate(utc.getUTCDate() + 4 - day);
  const yearStart = new Date(Date.UTC(utc.getUTCFullYear(), 0, 1));
  const week = Math.ceil((((utc - yearStart) / 86400000) + 1) / 7);
  return `${utc.getUTCFullYear()}-W${String(week).padStart(2, "0")}`;
}

function offsetWeek(amount) {
  const date = new Date();
  const day = date.getDay() || 7;
  date.setDate(date.getDate() - day + 4 + amount * 7);
  return isoWeek(date);
}

function fail(status, code, message, details = {}) {
  const error = new Error(message);
  error.status = status;
  error.code = code;
  error.message = message;
  error.details = details;
  throw error;
}

function defaultStore() {
  return {
    // NEEDS BACKEND: mock journal workflow fields and history.
    entries: [
      {
        studentId: "00000000-0000-4000-8000-000000000001",
        week: offsetWeek(-1),
        content: "Développement du premier écran et intégration des données de test.",
        submittedAt: new Date(Date.now() - 5 * 86400000).toISOString(),
        validated: false,
        state: "SUBMITTED",
        changeRequest: null,
        changeHistory: [],
      },
    ],
    // NEEDS BACKEND: mock notification recipients and journal notification shape.
    notifications: [],
  };
}

function readStore() {
  try {
    const stored = JSON.parse(localStorage.getItem(STORAGE_KEY));
    if (stored?.entries && stored?.notifications) return stored;
  } catch {
    // Storage unavailable or invalid: fall back to the mock seed.
  }
  const seeded = defaultStore();
  writeStore(seeded);
  return seeded;
}

function writeStore(store) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
  } catch {
    // The store remains usable for the lifetime of the page.
  }
}

let store = readStore();

export function resetMockJournalStore() {
  store = defaultStore();
  writeStore(store);
  window.dispatchEvent(new Event("pfe:mock-journals-changed"));
  return copy(store);
}

if (import.meta.env.DEV) {
  window.__pfeMock = window.__pfeMock || {};
  window.__pfeMock.resetJournals = resetMockJournalStore;
}

function persist() {
  writeStore(store);
  window.dispatchEvent(new Event("pfe:mock-journals-changed"));
}

export function canonicalStudentId(studentId, email = "") {
  const match = String(email).toLowerCase().match(/^etu(\d+)@pfe\.test$/);
  if (match) {
    if (Number(match[1]) === 36) {
      return "00000000-0000-4000-8000-000000000001";
    }
    return "00000000-0000-4000-8000-" + String(Number(match[1])).padStart(12, "0");
  }
  return studentId;
}

export function listMockJournalEntries(studentId) {
  return copy(store.entries
    .filter((entry) => entry.studentId === studentId)
    .sort((left, right) => right.week.localeCompare(left.week)));
}

export function ensureMockJournalEntry(entry) {
  const existing = store.entries.find((item) =>
    item.studentId === entry.studentId && item.week === entry.week,
  );
  if (existing) return copy(existing);
  store.entries.push({
    ...copy(entry),
    state: entry.validated ? "VALIDATED" : "SUBMITTED",
    changeRequest: entry.changeRequest || null,
    changeHistory: entry.changeHistory || [],
  });
  persist();
  return copy(store.entries.at(-1));
}

export function validateMockJournalEntry(studentId, week, comment = "", companyId = "") {
  const entry = store.entries.find((item) =>
    item.studentId === studentId && item.week === week,
  );
  if (!entry) fail(404, "NOT_FOUND", "Cette entrée de journal est introuvable.");
  const value = String(comment ?? "");
  if (value.length > 1000) {
    fail(400, "VALIDATION_ERROR", "Le commentaire ne peut pas dépasser 1000 caractères.");
  }
  if (entry.state !== "SUBMITTED") {
    fail(409, "CONFLICT", "Cette entrée ne peut plus être validée.");
  }
  // NEEDS BACKEND: validation fields and mock state transition.
  entry.validated = true;
  entry.validatedBy = companyId;
  entry.validatedAt = new Date().toISOString();
  entry.state = "VALIDATED";
  if (value.trim()) entry.comment = value.trim();
  else delete entry.comment;
  persist();
  addMockJournalNotification({
    studentId,
    role: "STUDENT",
    type: "JOURNAL",
    title: "Entrée validée",
    body: "Votre entrée de journal a été validée par l’entreprise.",
    refType: "JOURNAL",
    refId: week,
    level: "INFO",
  });
  return copy(entry);
}

export function requestMockJournalChanges(studentId, week, comment, companyName = "Entreprise") {
  const value = String(comment ?? "").trim();
  if (!value) fail(400, "VALIDATION_ERROR", "Le commentaire est obligatoire.", { field: "comment" });
  if (value.length > 1000) fail(400, "VALIDATION_ERROR", "Le commentaire ne peut pas dépasser 1000 caractères.", { field: "comment" });
  const entry = store.entries.find((item) =>
    item.studentId === studentId && item.week === week,
  );
  if (!entry) fail(404, "NOT_FOUND", "Cette entrée de journal est introuvable.");
  if (entry.validated || entry.state === "VALIDATED") {
    fail(409, "CONFLICT", "Cette entrée a déjà été validée.");
  }
  if (entry.state === "CHANGES_REQUESTED") {
    fail(409, "CONFLICT", "Une modification a déjà été demandée pour cette entrée.");
  }
  if (entry.state !== "SUBMITTED") {
    fail(409, "CONFLICT", "Cette entrée ne peut pas être renvoyée pour modification.");
  }
  // NEEDS BACKEND: changeRequest and changeHistory are mock-only workflow fields.
  entry.state = "CHANGES_REQUESTED";
  entry.changeRequest = {
    comment: value,
    requestedAt: new Date().toISOString(),
    requestedBy: companyName,
  };
  persist();
  addMockJournalNotification({
    studentId,
    role: "STUDENT",
    type: "JOURNAL",
    title: `Modification demandée sur votre journal (semaine ${week.match(/W(\d+)/)?.[1] || week})`,
    body: `${companyName} a demandé une modification. Ouvrez votre journal pour lire le commentaire.`,
    refType: "JOURNAL",
    refId: week,
    level: "WARNING",
  });
  return copy(entry);
}

export function putMockJournalEntry(studentId, week, content, studentName = "Étudiant") {
  const value = String(content ?? "");
  if (!value.trim()) fail(400, "VALIDATION_ERROR", "Le contenu est obligatoire.", { field: "content" });
  if (value.length > 5000) fail(400, "VALIDATION_ERROR", "Le contenu ne peut pas dépasser 5000 caractères.", { field: "content" });
  let entry = store.entries.find((item) =>
    item.studentId === studentId && item.week === week,
  );
  if (entry?.validated || entry?.state === "VALIDATED") {
    fail(409, "CONFLICT", "Cette entrée a déjà été validée.");
  }
  if (entry?.state === "CHANGES_REQUESTED") {
    // NEEDS BACKEND: mock resubmission moves the old request to history.
    entry.changeHistory = [...(entry.changeHistory || []), copy(entry.changeRequest)].filter(Boolean);
    entry.changeRequest = null;
  }
  if (!entry) {
    entry = {
      studentId,
      week,
      content: value,
      submittedAt: new Date().toISOString(),
      validated: false,
      state: "SUBMITTED",
      changeRequest: null,
      changeHistory: [],
    };
    store.entries.push(entry);
  } else {
    entry.content = value;
    entry.submittedAt = new Date().toISOString();
    entry.validated = false;
    entry.state = "SUBMITTED";
  }
  persist();
  addMockJournalNotification({
    studentId,
    role: "COMPANY",
    type: "JOURNAL",
    title: `Entrée modifiée par ${studentName}`,
    body: "Une nouvelle entrée de journal est disponible.",
    refType: "JOURNAL",
    refId: studentId,
    level: "INFO",
  });
  return copy(entry);
}

export function addMockJournalNotification(notification) {
  const item = {
    id: `journal-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    createdAt: new Date().toISOString(),
    read: false,
    level: "INFO",
    ...notification,
  };
  store.notifications.unshift(item);
  persist();
  return copy(item);
}

export function listMockJournalNotifications(role, studentId = "") {
  const canonical = studentId ? canonicalStudentId(studentId) : "";
  return copy(store.notifications
    .filter((item) => role === "STUDENT"
      ? item.role === "STUDENT" && item.studentId === canonical
      : item.role === "COMPANY")
    .sort((left, right) => right.createdAt.localeCompare(left.createdAt)));
}

export function markMockJournalNotificationRead(id) {
  const item = store.notifications.find((notification) => notification.id === id);
  if (item) item.read = true;
  persist();
  return copy(item);
}
