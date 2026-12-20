import {
  Bell,
  BookOpen,
  BriefcaseBusiness,
  Building2,
  FileClock,
  FileText,
  Layers,
  ShieldAlert,
  UsersRound,
} from "lucide-react";

function route(refType, path, value = null) {
  return { refType, path, value };
}

export const notificationRouteMaps = {
  ETU: {
    APPLICATION_STATUS_CHANGED: route("APPLICATION", "/student/candidatures"),
    CONVENTION_SIGNATURE_REQUIRED: route("CONVENTION", "/student/convention"),
    CONVENTION_REJECTED: route("CONVENTION", "/student/convention"),
    CONVENTION_APPROVED: route("CONVENTION", "/student/convention"),
    CONVENTION_READY_TO_SIGN: route("CONVENTION", "/student/convention"),
    CONVENTION_SIGNED: route("CONVENTION", "/student/convention"),
    CONVENTION_MODIFIED: route("CONVENTION", "/student/convention"),
    CONVENTION_CORRECTED: route("CONVENTION", "/student/convention"),
    CONVENTION_BLOCKED: route("CONVENTION", "/student/convention"),
    SUPERVISION_RESPONDED: route("SUPERVISION", "/student/encadrant"),
    SUPERVISION_ASSIGNED: route("SUPERVISION", "/student/encadrant"),
    JOURNAL_VALIDATED: route("JOURNAL", "/student/journal?week={week}", "week"),
    JOURNAL_CHANGES_REQUESTED: route("JOURNAL", "/student/journal?week={week}", "week"),
    JOURNAL_MISSING: route("JOURNAL", "/student/journal?week={week}", "week"),
    NO_INTERNSHIP_DEADLINE: route(null, "/student/candidatures"),
    REPORT_REVIEWED: route("REPORT", "/student/rapport"),
    REPORT_VALIDATED: route("REPORT", "/student/rapport"),
  },
  ENT: {
    APPLICATION_RECEIVED: route("APPLICATION", "/company/candidatures?offer={offerId}", "offerId"),
    CONVENTION_SIGNATURE_REQUIRED: route("CONVENTION", "/company/conventions/{refId}"),
    CONVENTION_REJECTED: route("CONVENTION", "/company/conventions/{refId}"),
    CONVENTION_MODIFIED: route("CONVENTION", "/company/conventions/{refId}"),
    CONVENTION_CORRECTED: route("CONVENTION", "/company/conventions/{refId}"),
    CONVENTION_APPROVED: route("CONVENTION", "/company/conventions/{refId}"),
    CONVENTION_BLOCKED: route("CONVENTION", "/company/conventions/{refId}"),
    JOURNAL_SUBMITTED: route("JOURNAL", "/company/journaux"),
    JOURNAL_RESUBMITTED: route("JOURNAL", "/company/journaux"),
    REPORT_SUBMITTED: route("REPORT", "/company/rapports"),
    REPORT_VALIDATED: route("REPORT", "/company/rapports"),
  },
  ENS: {
    SUPERVISION_REQUESTED: route("SUPERVISION", "/teacher/demandes"),
    SUPERVISION_ASSIGNED: route("SUPERVISION", "/teacher/etudiants"),
    REPORT_SUBMITTED: route("REPORT", "/teacher/rapports"),
    REPORT_VALIDATED: route("REPORT", "/teacher/rapports"),
  },
  RESP: {
    CONVENTION_SIGNATURE_REQUIRED: route("CONVENTION", "/responsable/conventions/{refId}"),
    CONVENTION_READY_TO_SIGN: route("CONVENTION", "/responsable/conventions/{refId}"),
    CONVENTION_REJECTED: route("CONVENTION", "/responsable/conventions/{refId}"),
    CONVENTION_MODIFIED: route("CONVENTION", "/responsable/conventions/{refId}"),
    CONVENTION_STUCK: route("CONVENTION", "/responsable/conventions/{refId}"),
    SUPERVISION_ASSIGNED: route("SUPERVISION", "/responsable/encadrement"),
  },
  ADM: {
    INSTITUTION_WITHOUT_RESPONSABLE: route("INSTITUTION", "/admin/etablissements/{refId}"),
    DEPARTMENT_WITHOUT_SPECIALTY: route("INSTITUTION", "/admin/etablissements/{institutionId}", "institutionId"),
    CONVENTION_WAITING_NO_RESPONSABLE: route("CONVENTION", "/admin/etablissements"),
    ADMIN_ACCOUNT_CREATED: route("USER", "/admin/comptes"),
    ADMIN_ROLE_GRANTED: route("USER", "/admin/comptes"),
  },
};

const iconsByType = {
  APPLICATION_RECEIVED: BriefcaseBusiness,
  APPLICATION_STATUS_CHANGED: BriefcaseBusiness,
  CONVENTION_SIGNATURE_REQUIRED: FileText,
  CONVENTION_REJECTED: FileText,
  CONVENTION_APPROVED: FileText,
  CONVENTION_STUCK: FileClock,
  CONVENTION_READY_TO_SIGN: FileText,
  CONVENTION_SIGNED: FileText,
  CONVENTION_MODIFIED: FileText,
  CONVENTION_CORRECTED: FileText,
  CONVENTION_BLOCKED: FileClock,
  SUPERVISION_REQUESTED: UsersRound,
  SUPERVISION_RESPONDED: UsersRound,
  SUPERVISION_ASSIGNED: UsersRound,
  JOURNAL_SUBMITTED: BookOpen,
  JOURNAL_VALIDATED: BookOpen,
  JOURNAL_CHANGES_REQUESTED: BookOpen,
  JOURNAL_RESUBMITTED: BookOpen,
  JOURNAL_MISSING: BookOpen,
  NO_INTERNSHIP_DEADLINE: Bell,
  REPORT_SUBMITTED: FileText,
  REPORT_REVIEWED: FileText,
  REPORT_VALIDATED: FileText,
  INSTITUTION_WITHOUT_RESPONSABLE: Building2,
  DEPARTMENT_WITHOUT_SPECIALTY: Layers,
  CONVENTION_WAITING_NO_RESPONSABLE: FileClock,
  ADMIN_ACCOUNT_CREATED: ShieldAlert,
  ADMIN_ROLE_GRANTED: ShieldAlert,
};

function referencedValue(item, field) {
  const refId = item.refId || "";
  if (field === "offerId" || field === "institutionId") {
    return refId.split("#")[0];
  }
  if (field === "week") {
    const parts = refId.split("#");
    return parts[parts.length - 1];
  }
  return refId;
}

function validRoute(entry, item) {
  if (!entry || (entry.refType === null
    ? Boolean(item.refType || item.refId)
    : entry.refType !== item.refType)) return false;
  return !entry.path.includes("{") || Boolean(item.refId);
}

export function getNotificationDestination(routeMap, item, homePath) {
  const entry = routeMap?.[item?.type];
  if (!validRoute(entry, item)) return homePath;
  const value = entry.value ? referencedValue(item, entry.value) : item.refId || "";
  if (entry.path.includes("{") && !value) return homePath;
  return entry.path
    .replace("{offerId}", encodeURIComponent(value))
    .replace("{institutionId}", encodeURIComponent(value))
    .replace("{week}", encodeURIComponent(value))
    .replace("{refId}", encodeURIComponent(value));
}

export function getNotificationIcon(routeMap, item) {
  const entry = routeMap?.[item?.type];
  if (!validRoute(entry, item)) return Bell;
  return iconsByType[item.type] || Bell;
}

export function getNotificationErrorMessage(error) {
  if (error?.status === 429) {
    return "Trop de requêtes, réessayez dans un instant";
  }
  return error?.message || "Une erreur est survenue. Réessayez.";
}
