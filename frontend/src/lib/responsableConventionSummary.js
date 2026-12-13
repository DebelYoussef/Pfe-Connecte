export function isResponsibleConventionBlocked(convention, now = Date.now()) {
  if (!convention?.stepSince || convention.state === "APPROVED") return false;
  const timestamp = new Date(convention.stepSince).getTime();
  return Number.isFinite(timestamp) && now - timestamp > 5 * 24 * 60 * 60 * 1000;
}

export function getResponsibleConventionCounts(items = []) {
  const counts = {
    toSign: 0,
    toCorrect: 0,
    blocked: 0,
  };
  for (const item of items) {
    if (
      item.state === "SIGNED_COMPANY" &&
      item.currentActorId === `RESP#${item.etab}`
    ) {
      counts.toSign += 1;
    }
    if (item.state === "DRAFT") counts.toCorrect += 1;
    if (isResponsibleConventionBlocked(item)) counts.blocked += 1;
  }
  return counts;
}

export async function fetchAllResponsibleConventions(listPage, params = {}) {
  const items = [];
  let cursor = null;
  do {
    const page = await listPage({ ...params, limit: 100, cursor });
    items.push(...(page.items || []));
    cursor = page.nextCursor || null;
  } while (cursor);
  return items;
}
