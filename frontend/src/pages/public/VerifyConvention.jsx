import { CheckCircle2, RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import ThemeToggle from "../../components/ThemeToggle";
import Skeleton from "../../components/ui/Skeleton";
import { verifyConvention } from "../../services.conventions";

function formatDateTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("fr-FR", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

export default function VerifyConvention() {
  const { id } = useParams();
  const [loading, setLoading] = useState(true);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [checkedAt, setCheckedAt] = useState(null);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const response = await verifyConvention(id);
      setResult(response);
      setCheckedAt(new Date());
    } catch (loadError) {
      setError(loadError);
      setCheckedAt(new Date());
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load();
  }, [id]);

  return (
    <main className="public-verification-page">
      <div className="public-verification-topbar">
        <span className="brand-monogram">PFE</span>
        <ThemeToggle />
      </div>

      <section className="public-verification-content" aria-live="polite">
        {loading ? (
          <div className="public-verification-card" aria-label="Chargement de la vérification">
            <Skeleton />
            <Skeleton />
            <Skeleton />
          </div>
        ) : error ? (
          <div className="public-verification-card public-verification-neutral" role="alert">
            {error.status === 429
              ? "Trop de requêtes, réessayez dans un instant"
              : "Serveur injoignable"}
            <button type="button" className="secondary-button" onClick={load}>
              <RefreshCw size={15} aria-hidden="true" />
              Réessayer
            </button>
            {checkedAt && (
              <small>Vérification effectuée le {formatDateTime(checkedAt)}</small>
            )}
          </div>
        ) : result?.verified ? (
          <article className="public-verification-card public-verification-success">
            <CheckCircle2 size={34} aria-hidden="true" />
            <strong className="public-verification-title">Convention vérifiée et validée</strong>
            {result.etab && <p>{result.etab}</p>}
            {result.shortRef && <strong>{result.shortRef}</strong>}
            {result.approvedAt && (
              <span>Approuvée le {formatDateTime(result.approvedAt)}</span>
            )}
            {checkedAt && (
              <small>Vérification effectuée le {formatDateTime(checkedAt)}</small>
            )}
          </article>
        ) : (
          <article className="public-verification-card public-verification-neutral">
            <p>{result?.message || "Convention non vérifiée"}</p>
            {checkedAt && (
              <small>Vérification effectuée le {formatDateTime(checkedAt)}</small>
            )}
          </article>
        )}
      </section>
    </main>
  );
}
