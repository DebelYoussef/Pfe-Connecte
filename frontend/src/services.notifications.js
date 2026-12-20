import { api } from "./api";

export const REAL = {
  notifications: true,
};

let mockNotifications = [];

function queryString({ limit = 20, cursor } = {}) {
  const query = new URLSearchParams({ limit: String(limit) });
  if (cursor) query.set("cursor", cursor);
  return `?${query}`;
}

export async function listNotifications({ limit = 20, cursor } = {}) {
  if (REAL.notifications) {
    return api(`/v1/notifications${queryString({ limit, cursor })}`);
  }
  const start = cursor ? Number(cursor) : 0;
  const items = mockNotifications.slice(start, start + limit);
  const next = start + limit;
  return {
    items: items.map((item) => ({ ...item })),
    nextCursor: next < mockNotifications.length ? String(next) : null,
  };
}

export async function markNotificationRead(id) {
  if (REAL.notifications) {
    return api(`/v1/notifications/${encodeURIComponent(id)}/read`, {
      method: "PATCH",
    });
  }
  const notification = mockNotifications.find((item) => item.id === id);
  if (!notification) {
    throw {
      status: 404,
      code: "NOT_FOUND",
      message: "Cette notification n’existe plus.",
      details: {},
    };
  }
  notification.read = true;
  return { ...notification };
}

export async function markAllRead() {
  if (REAL.notifications) {
    return api("/v1/notifications/read-all", { method: "POST" });
  }
  let updated = 0;
  mockNotifications = mockNotifications.map((item) => {
    if (item.read) return item;
    updated += 1;
    return { ...item, read: true };
  });
  return { updated };
}
