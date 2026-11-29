import { ArrowRight } from "lucide-react";

export default function NextStepCard({ next, onAction }) {
  return (
    <section className="convention-next-step" aria-label="Prochaine étape">
      <div>
        <h3>Prochaine étape</h3>
        <p className="convention-next-step-title">{next.title}</p>
        <p className="convention-next-step-message">{next.message}</p>
      </div>
      {next.action && (
        <button
          className="convention-next-step-button"
          type="button"
          onClick={() => onAction(next)}
        >
          {next.action === "complete"
            ? "Aller au formulaire"
            : next.action === "sign"
              ? "Signer"
              : next.action === "supervisor"
                ? "Choisir un encadrant"
                : "Enregistrer mes informations"}
          <ArrowRight aria-hidden="true" size={16} />
        </button>
      )}
    </section>
  );
}
