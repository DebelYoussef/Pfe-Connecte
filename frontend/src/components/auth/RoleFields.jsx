import { useMemo, useState } from "react";
import { X } from "lucide-react";
import useReferenceData from "../../hooks/useReferenceData";
import Skeleton from "../ui/Skeleton";
import ErrorBanner from "../ErrorBanner";

const SKILLS = [
  "python", "java", "aws", "docker", "react", "sql", "spring", "linux",
  "kubernetes", "django", "typescript", "git", "mongodb", "node", "angular",
];
const GOVERNORATES = [
  "Tunis", "Sousse", "Sfax", "Monastir", "Nabeul", "Gabès", "Gafsa", "Bizerte",
];

function Select({ id, label, value, onChange, onBlur, options, error, disabled, disabledTooltip, loading, emptyMessage }) {
  return (
    <div className="field-group">
      <label htmlFor={id}>{label}</label>
      {loading ? <Skeleton className="signup-reference-skeleton" /> : (
        <div title={disabled ? disabledTooltip : undefined}>
          <select
            id={id}
            value={value}
            onChange={(event) => onChange(event.target.value)}
            onBlur={onBlur}
            disabled={disabled}
            aria-invalid={error ? "true" : undefined}
          >
            <option value="">{emptyMessage || "Sélectionner"}</option>
            {options.map((option) => {
              const item = typeof option === "string" ? { value: option, label: option } : option;
              return <option key={item.value} value={item.value}>{item.label}</option>;
            })}
          </select>
        </div>
      )}
      {error && <p id={`${id}-error`} className="field-error">{error}</p>}
    </div>
  );
}

function Tags({ label, values, onChange, optional = false }) {
  const [text, setText] = useState("");
  function add(value) {
    const tag = value.trim().toLowerCase();
    if (tag && !values.includes(tag) && values.length < 10) onChange([...values, tag]);
    setText("");
  }
  return (
    <div className="field-group">
      <label>{label}{optional && <span className="optional-label"> (facultatif)</span>}</label>
      <div className="tag-input-wrap">
        {values.map((value) => (
          <span className="tag-chip" key={value}>
            {value}
            <button type="button" onClick={() => onChange(values.filter((item) => item !== value))} aria-label={`Supprimer ${value}`}>
              <X size={13} />
            </button>
          </span>
        ))}
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if ((event.key === "Enter" || event.key === ",") && text.trim()) {
              event.preventDefault();
              add(text);
            }
          }}
          onBlur={() => text.trim() && add(text)}
          placeholder="Écrire puis appuyer sur Entrée"
        />
      </div>
      {!optional && (
        <div className="tag-suggestions">
          <span>Suggestions :</span>
          {SKILLS.slice(0, 6).map((skill) => (
            <button type="button" key={skill} onClick={() => add(skill)}>{skill}</button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function RoleFields({
  role,
  values,
  setValue,
  errors = {},
  blur = () => {},
  idPrefix = "",
}) {
  const reference = useReferenceData({
    etab: role === "ETU" || role === "ENS" ? values.etab : "",
    department: role === "ETU" ? values.department : "",
  });
  const institutions = useMemo(
    () => reference.institutions.map((item) => ({ value: item.id, label: item.name })),
    [reference.institutions],
  );
  const departments = useMemo(
    () => reference.departments
      .filter((item) => values.etab && item.id.startsWith(`${values.etab}#`))
      .map((item) => ({ value: item.code, label: item.name })),
    [reference.departments, values.etab],
  );
  const selectedDepartment = reference.departments.find(
    (item) => item.code === values.department && item.id.startsWith(`${values.etab}#`),
  );
  const specialties = useMemo(
    () => reference.specialties
      .filter((item) => selectedDepartment && item.id.startsWith(`${selectedDepartment.id}#`))
      .map((item) => ({ value: item.code, label: item.name })),
    [reference.specialties, selectedDepartment],
  );
  const prefix = idPrefix ? `${idPrefix}-` : "";

  if (role === "ENT") {
    return (
      <div className="field-group">
        <label htmlFor={`${prefix}companyName`}>Nom de l’entreprise</label>
        <input
          id={`${prefix}companyName`}
          value={values.companyName || ""}
          onChange={(event) => setValue("companyName", event.target.value)}
          onBlur={() => blur("companyName")}
          aria-invalid={errors.companyName ? "true" : undefined}
        />
        {errors.companyName && <p id={`${prefix}companyName-error`} className="field-error">{errors.companyName}</p>}
      </div>
    );
  }

  if (role === "ENS") {
    return (
      <>
        {reference.error && <ErrorBanner title="Listes indisponibles" message={reference.error.message || "Les listes de référence sont indisponibles."} onRetry={reference.retry} />}
        <Select
          id={`${prefix}etab`}
          label="Établissement"
          value={values.etab || ""}
          onChange={(value) => setValue("etab", value)}
          onBlur={() => blur("etab")}
          options={institutions}
          error={errors.etab}
          loading={reference.loading && !institutions.length}
          disabled={!institutions.length}
          disabledTooltip="Les établissements ne sont pas disponibles."
          emptyMessage="Aucune option disponible pour le moment."
        />
        <Tags label="Domaines d’expertise" values={values.expertise || []} onChange={(value) => setValue("expertise", value)} optional />
      </>
    );
  }

  return (
    <>
      {reference.error && <ErrorBanner title="Listes indisponibles" message={reference.error.message || "Les listes de référence sont indisponibles."} onRetry={reference.retry} />}
      <Select
        id={`${prefix}etab`}
        label="Établissement"
        value={values.etab || ""}
        onChange={(value) => setValue("etab", value)}
        onBlur={() => blur("etab")}
        options={institutions}
        error={errors.etab}
        loading={reference.loading && !institutions.length}
        disabled={!institutions.length}
        disabledTooltip="Les établissements ne sont pas disponibles."
        emptyMessage="Aucune option disponible pour le moment."
      />
      <div className="name-grid">
        <Select
          id={`${prefix}department`}
          label="Département"
          value={values.department || ""}
          onChange={(value) => setValue("department", value)}
          onBlur={() => blur("department")}
          options={departments}
          error={errors.department}
          loading={Boolean(values.etab && reference.loading)}
          disabled={!values.etab || !departments.length}
          disabledTooltip={!values.etab ? "Choisissez d’abord un établissement." : "Aucun département disponible."}
        />
        <Select
          id={`${prefix}specialty`}
          label="Spécialité"
          value={values.specialty || ""}
          onChange={(value) => setValue("specialty", value)}
          onBlur={() => blur("specialty")}
          options={specialties}
          error={errors.specialty}
          loading={Boolean(values.department && reference.loading)}
          disabled={!values.department || !specialties.length}
          disabledTooltip={!values.department ? "Choisissez d’abord un département." : "Aucune spécialité disponible."}
        />
      </div>
      <Select
        id={`${prefix}gouvernorat`}
        label="Gouvernorat"
        value={values.gouvernorat || ""}
        onChange={(value) => setValue("gouvernorat", value)}
        onBlur={() => blur("gouvernorat")}
        options={GOVERNORATES}
        error={errors.gouvernorat}
      />
      <Tags label="Compétences" values={values.skills || []} onChange={(value) => setValue("skills", value)} />
    </>
  );
}
