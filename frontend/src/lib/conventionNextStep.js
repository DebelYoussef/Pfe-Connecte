function requiredProgress(convention, source) {
  const fields = (convention?.templateSnapshot?.sections || []).flatMap(
    (section) => section.fields || [],
  );
  const required = fields.filter(
    (field) => field.source === source && field.required,
  );
  const missing = required.filter(
    (field) => !String(convention?.values?.[field.key] ?? "").trim(),
  );
  return { missing, count: missing.length };
}

function draftReason(convention) {
  if (convention?.rejectionReason) {
    return `Motif du refus : ${convention.rejectionReason}`;
  }
  const events = convention?.events || [];
  const latestReset = [...events]
    .reverse()
    .find((event) => ["REJECTED", "MODIFIED"].includes(event.type));
  if (latestReset?.type === "REJECTED" && latestReset.reason) {
    return `Motif du refus : ${latestReset.reason}`;
  }
  if (latestReset?.type === "MODIFIED") {
    return "Les signatures ont été annulées après une modification. La convention doit être corrigée puis signée à nouveau.";
  }
  return "";
}

function step(title, message, action = null, fieldKey = null) {
  return { title, message, action, fieldKey };
}

function countLabel(count) {
  return `${count} champ${count === 1 ? "" : "s"}`;
}

function requiredCountLabel(count) {
  return `${countLabel(count)} obligatoire${count === 1 ? "" : "s"}`;
}

export function nextStep(convention, role) {
  const student = requiredProgress(convention, "STUDENT");
  const company = requiredProgress(convention, "COMPANY");
  const studentId = convention?.studentId;
  const companyId = convention?.companyId;
  const state = convention?.state;
  const isStudent = role === "ETU";
  const resetReason = state === "DRAFT" ? draftReason(convention) : "";

  if (resetReason) {
    const partyMissing = isStudent ? student.missing : company.missing;
    return step(
      "Convention en brouillon",
      resetReason,
      partyMissing.length ? "complete" : null,
      partyMissing[0]?.key,
    );
  }

  if (state === "APPROVED") {
    return isStudent
      ? step(
          "Convention approuvée",
          "Votre convention est approuvée par le responsable.",
          "supervisor",
        )
      : step(
          "Convention approuvée",
          "La convention a été approuvée par le responsable.",
        );
  }

  if (isStudent) {
    if (student.count) {
      return step(
        "Complétez vos informations",
        `Complétez vos informations : il reste ${requiredCountLabel(student.count)}.`,
        "complete",
        student.missing[0]?.key,
      );
    }
    if (state === "SIGNED_STUDENT") {
      return step(
        "Signature enregistrée",
        "Vous avez signé. En attente de l’entreprise.",
      );
    }
    if (state === "SIGNED_COMPANY") {
      return step(
        "En attente du responsable",
        "La convention attend l’approbation du responsable.",
      );
    }
    if (company.count) {
      return step(
        "En attente de l’entreprise",
        `En attente de l’entreprise : il lui reste ${countLabel(company.count)}.`,
      );
    }
    if (convention?.unsavedChanges) {
      return step(
        "Enregistrez vos modifications",
        "Enregistrez les informations saisies avant de poursuivre.",
        "save",
      );
    }
    if (
      state === "SUBMITTED" &&
      convention?.currentActorId === studentId &&
      !convention?.signatures?.some((signature) => signature.role === "ETU")
    ) {
      if (convention.canSign === false) {
        return step(
          "Prête à signer",
          convention.signBlockedReason || "Vérifiez les informations avant de signer.",
        );
      }
      return step("Votre prochaine étape", "Vous pouvez signer la convention.", "sign");
    }
    return step(
      "En attente de la prochaine étape",
      "La convention suivra son circuit de signature.",
    );
  }

  if (!isStudent && company.count) {
    return step(
      "Complétez vos informations",
      `Complétez vos informations : il reste ${requiredCountLabel(company.count)}.`,
      "complete",
      company.missing[0]?.key,
    );
  }
  if (state === "SIGNED_COMPANY") {
    return step(
      "En attente du responsable",
      "La convention attend l’approbation du responsable.",
    );
  }
  if (state === "SIGNED_STUDENT") {
    if (student.count) {
      return step(
        "En attente de l’étudiant",
        `L’étudiant doit compléter sa partie : il lui reste ${requiredCountLabel(student.count)}.`,
      );
    }
    if (convention?.unsavedChanges) {
      return step(
        "Enregistrez vos modifications",
        "Enregistrez les informations saisies avant de poursuivre.",
        "save",
      );
    }
    if (convention?.currentActorId === companyId) {
      if (convention.canSign === false) {
        return step(
          "Prête à signer",
          convention.signBlockedReason || "Vérifiez les informations avant de signer.",
        );
      }
      return step("Votre prochaine étape", "Vous pouvez signer la convention.", "sign");
    }
    return step(
      "En attente de l’entreprise",
      "La convention suivra son circuit de signature.",
    );
  }
  if (state === "SUBMITTED") {
    if (convention?.unsavedChanges) {
      return step(
        "Enregistrez vos modifications",
        "Enregistrez les informations saisies avant de poursuivre.",
        "save",
      );
    }
    return step(
      "En attente de l’étudiant",
      "L’étudiant doit d’abord signer la convention.",
    );
  }
  if (student.count) {
    return step(
      "En attente de l’étudiant",
      `L’étudiant doit compléter sa partie : il lui reste ${requiredCountLabel(student.count)}.`,
    );
  }
  if (convention?.unsavedChanges) {
    return step(
      "Enregistrez vos modifications",
      "Enregistrez les informations saisies avant de poursuivre.",
      "save",
    );
  }
  return step(
    "En attente de la prochaine étape",
    "La convention suivra son circuit de signature.",
  );
}
