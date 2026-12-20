import { Check } from "lucide-react";

const STEPS = ["Étudiant", "Entreprise", "Responsable", "Approuvée"];

export default function ConventionTracker({ doneSteps = [], waitingFor, state }) {
  const completed = state === "APPROVED" ? STEPS.map(() => true) : doneSteps;
  return (
    <>
      <div className="convention-tracker" aria-label="Étapes de la convention">
        {STEPS.map((label, index) => (
          <div
            className={completed[index] ? "tracker-step done" : "tracker-step"}
            key={label}
            aria-current={completed[index] ? "step" : undefined}
          >
            <span>
              {completed[index] ? (
                <Check aria-hidden="true" size={15} />
              ) : (
                index + 1
              )}
            </span>
            <small>{label}</small>
          </div>
        ))}
      </div>
      {waitingFor && (
        <p className="convention-tracker-waiting">
          En attente de : {waitingFor}
        </p>
      )}
    </>
  );
}
