import { createContext, useContext } from "react";

export const CompanyContext = createContext(null);

export function useCompany() {
  const value = useContext(CompanyContext);
  if (!value) throw new Error("useCompany doit être utilisé dans CompanyLayout.");
  return value;
}

export function describeCompanyError(error) {
  if (error?.status === 403) return "Vous n’avez pas accès à cette ressource.";
  if (error?.status === 404) return "Cette ressource est introuvable.";
  if (error?.status === 409) return error.message || "Cette action n’est plus valide.";
  if (error?.status === 400) return error.message || "Vérifiez les informations saisies.";
  if (error?.status === 0) return "Le serveur est injoignable. Vérifiez votre connexion.";
  return error?.message || "Une erreur est survenue. Réessayez.";
}
