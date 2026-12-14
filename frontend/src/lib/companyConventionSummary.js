export function getCompanyConventionAction(convention, companyId) {
  if (convention?.state === "APPROVED") return "APPROVED";
  if (
    convention?.completion?.company &&
    convention.completion.company.done < convention.completion.company.total
  ) {
    return "TO_COMPLETE";
  }
  if (
    convention?.state === "SIGNED_STUDENT" &&
    convention.currentActorId === companyId
  ) {
    return "TO_SIGN";
  }
  return "IN_PROGRESS";
}

export function countCompanyConventionActions(conventions, companyId) {
  return (conventions || []).filter((convention) =>
    ["TO_COMPLETE", "TO_SIGN"].includes(
      getCompanyConventionAction(convention, companyId),
    ),
  ).length;
}

export function getCompanyConventionCounts(conventions, companyId) {
  const counts = {
    TO_COMPLETE: 0,
    TO_SIGN: 0,
    IN_PROGRESS: 0,
    APPROVED: 0,
    ALL: (conventions || []).length,
  };
  for (const convention of conventions || []) {
    const action = getCompanyConventionAction(convention, companyId);
    counts[action] += 1;
  }
  return counts;
}

export function getCompanyConventionWaitingFor(convention, companyId) {
  if (convention?.state === "APPROVED") return "—";
  if (convention?.currentActorId === companyId) return "vous";
  if (convention?.currentActorId === convention?.studentId) {
    return "l’étudiant";
  }
  if (String(convention?.currentActorId || "").startsWith("RESP#")) {
    return "le responsable";
  }
  if (convention?.state === "SIGNED_STUDENT") return "l’entreprise";
  return "le responsable";
}

export async function fetchAllCompanyConventions(listPage) {
  const items = [];
  let cursor = null;
  do {
    const page = await listPage({ limit: 100, cursor });
    items.push(...(page.items || []));
    cursor = page.nextCursor || null;
  } while (cursor);
  return items;
}
