import { useCallback, useEffect, useState } from "react";
import { getMyConvention, getMySupervision } from "../services";
// NEEDS BACKEND: la supervision reste dans le chemin mock jusqu’à son branchement API.
export default function useInternshipStatus() {
  const [state, setState] = useState({
    loading: true,
    error: null,
    convention: null,
    supervision: null,
  });
  const refresh = useCallback(() => {
    setState((s) => ({ ...s, loading: true, error: null }));
    return Promise.all([getMyConvention(), getMySupervision()])
      .then(([convention, supervision]) =>
        setState({ loading: false, error: null, convention, supervision }),
      )
      .catch((error) => setState((s) => ({ ...s, loading: false, error })));
  }, []);
  useEffect(() => {
    refresh();
    window.addEventListener("pfe:convention-data-changed", refresh);
    return () => window.removeEventListener("pfe:convention-data-changed", refresh);
  }, [refresh]);
  const status =
    state.convention?.state === "APPROVED"
      ? "approved"
      : state.convention
        ? "pending"
        : "none";
  return { ...state, status, refresh };
}
