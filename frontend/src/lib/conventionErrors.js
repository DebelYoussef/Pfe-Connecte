export function mapConventionError(error) {
  if (!error) return { message: "Une erreur est survenue.", kind: "generic" };
  if (error.status === 0 || error.code === "NETWORK_ERROR") {
    return { message: "Serveur injoignable", kind: "network" };
  }
  if (error.status === 429) {
    return { message: "Trop de requêtes, réessayez dans un instant", kind: "rate" };
  }
  if (error.status === 403 && error.code === "FIELD_NOT_ALLOWED") {
    return { message: "Ce champ n'est pas modifiable par votre rôle.", kind: "field" };
  }
  if (error.status === 409 && error.code === "DOCUMENT_FROZEN") {
    return {
      message: "Le document est figé : une signature existe. Demandez une modification pour le rééditer.",
      kind: "refetch",
    };
  }
  if (error.status === 409 && error.code === "DOCUMENT_INCOMPLETE") {
    return {
      message: `Il manque : ${(error.details?.missing ?? []).join(", ")}`,
      kind: "incomplete",
    };
  }
  if (error.status === 409 && error.code === "NOT_YOUR_TURN") {
    return { message: "Ce n'est pas votre tour de signer.", kind: "refetch" };
  }
  if (error.status === 409 && error.code === "DOCUMENT_CHANGED") {
    return {
      message: "Le document a été modifié depuis la première signature.",
      kind: "refetch",
    };
  }
  if (error.status === 400 && error.details?.fields) {
    return { message: error.message || "Vérifiez les champs.", fields: error.details.fields, kind: "fields" };
  }
  if (error.status === 403) {
    return { message: "Accès interdit.", kind: "forbidden", title: "Accès interdit" };
  }
  if (error.status === 404) {
    return { message: "Convention introuvable.", kind: "notFound", title: "Page introuvable" };
  }
  return { message: error.message || "Une erreur est survenue.", kind: "generic" };
}
