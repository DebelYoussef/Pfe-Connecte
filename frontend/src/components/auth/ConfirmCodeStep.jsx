import { LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../../api";
import ErrorBanner from "../ErrorBanner";

export default function ConfirmCodeStep({
  email,
  destination,
  password,
  onConfirmed,
  onBack,
}) {
  const [code, setCode] = useState("");
  const [codeError, setCodeError] = useState("");
  const [banner, setBanner] = useState(null);
  const [loading, setLoading] = useState(false);
  const [countdown, setCountdown] = useState(30);
  const [resending, setResending] = useState(false);

  useEffect(() => {
    if (countdown <= 0) return undefined;
    const timer = window.setInterval(() => {
      setCountdown((value) => Math.max(0, value - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [countdown]);

  async function confirm(nextCode = code) {
    if (loading || nextCode.length !== 6) return;
    setLoading(true);
    setCodeError("");
    setBanner(null);
    try {
      await api("/v1/auth/confirm", {
        method: "POST",
        body: { email, code: nextCode },
      });
      await onConfirmed();
    } catch (confirmError) {
      if (confirmError.code === "INVALID_CODE") {
        setCodeError("Code incorrect.");
      } else if (confirmError.code === "CODE_EXPIRED") {
        setCodeError("Ce code a expiré.");
        setCountdown(0);
      } else if (confirmError.code === "SIGNUP_EXPIRED") {
        setBanner({
          title: "Inscription expirée",
          message: "Votre inscription a expiré. Recommencez.",
        });
        window.setTimeout(() => onBack(), 1200);
      } else if (confirmError.status === 429) {
        setBanner({
          title: "Trop de tentatives",
          message: "Trop de tentatives, réessayez dans un instant.",
        });
      } else if (confirmError.status === 502) {
        setBanner({
          title: "Service indisponible",
          message: "Service d’authentification indisponible, réessayez plus tard.",
        });
      } else {
        setBanner({
          title: "Confirmation impossible",
          message: confirmError.message || "Réessayez dans un instant.",
        });
      }
    } finally {
      setLoading(false);
    }
  }

  async function resend() {
    if (countdown > 0 || resending) return;
    setResending(true);
    setBanner(null);
    try {
      await api("/v1/auth/resend-code", {
        method: "POST",
        body: { email },
      });
      setCountdown(30);
    } catch (resendError) {
      setBanner({
        title: resendError.status === 429 ? "Trop de tentatives" : "Échec de l’envoi",
        message: resendError.status === 429
          ? "Trop de tentatives, réessayez dans un instant."
          : "Impossible de renvoyer le code.",
      });
    } finally {
      setResending(false);
    }
  }

  function changeCode(value) {
    const digits = value.replace(/\D/g, "").slice(0, 6);
    setCode(digits);
    setCodeError("");
    if (digits.length === 6) void confirm(digits);
  }

  return (
    <div className="confirmation-step">
      {banner && (
        <ErrorBanner
          title={banner.title}
          message={banner.message}
          onClose={() => setBanner(null)}
        />
      )}
      <p>Un code à 6 chiffres a été envoyé à {destination || email}. Pensez à vérifier vos courriers indésirables.</p>
      <div className="field-group">
        <label htmlFor="confirmation-code">Code de confirmation</label>
        <input
          id="confirmation-code"
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          value={code}
          onChange={(event) => changeCode(event.target.value)}
          onPaste={(event) => {
            event.preventDefault();
            changeCode(event.clipboardData.getData("text"));
          }}
          aria-invalid={codeError ? "true" : undefined}
          aria-describedby={codeError ? "confirmation-code-error" : undefined}
        />
        {codeError && <p id="confirmation-code-error" className="field-error">{codeError}</p>}
      </div>
      <button className="submit-button" type="button" disabled={loading || code.length !== 6} onClick={() => void confirm()}>
        {loading ? <><LoaderCircle className="spinner" size={18} /> Vérification…</> : "Confirmer"}
      </button>
      <button
        className="secondary-button"
        type="button"
        disabled={countdown > 0 || resending}
        title={countdown > 0 ? `Renvoyer dans ${countdown} secondes` : "Renvoyer le code"}
        onClick={() => void resend()}
      >
        {countdown > 0 ? `Renvoyer le code (${countdown}s)` : resending ? "Envoi…" : "Renvoyer le code"}
      </button>
      <button className="text-button" type="button" onClick={onBack}>Modifier l’adresse e-mail</button>
      {password === undefined && <span hidden />}
    </div>
  );
}
