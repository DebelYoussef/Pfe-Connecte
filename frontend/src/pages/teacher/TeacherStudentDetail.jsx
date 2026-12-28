import { useCallback, useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import EmptyState from "../../components/ui/EmptyState";
import Skeleton from "../../components/ui/Skeleton";
import StatusBadge from "../../components/ui/StatusBadge";
import {
  listMySupervisions,
  listStudentJournals,
} from "../../services.teacher";
import { formatWeekRange, weekEnd, weekNumber } from "../student/parts/weeks";
import "./teacherStudentDetail.css";

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("fr-FR", {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

function journalStatus(entry) {
  if (entry.state === "CHANGES_REQUESTED") return { code: "CHANGES_REQUESTED", label: "Modification demandée" };
  if (entry.validated) return { code: "VALIDATED", label: "Validée" };
  const due = weekEnd(entry.week);
  due.setDate(due.getDate() + 7);
  return new Date(entry.submittedAt) > due
    ? { code: "PENDING", label: "En retard" }
    : { code: "SUBMITTED", label: "Soumise" };
}

export default function TeacherStudentDetail() {
  const { studentId } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = searchParams.get("tab") === "report" ? "report" : "journal";
  const [data, setData] = useState({
    loading: true,
    error: null,
    forbidden: false,
    student: null,
    journals: [],
  });

  const fetchData = useCallback(async () => {
    const { items: supervisions } = await listMySupervisions();
    const student = supervisions.find(
      (item) =>
        item.studentId === studentId &&
        ["ACCEPTED", "ASSIGNED"].includes(item.status),
    );
    if (!student) {
      return {
        loading: false,
        error: "Ce dossier n’est pas accessible à votre compte.",
        forbidden: true,
        student: null,
        journals: [],
      };
    }
    const journals = await listStudentJournals(studentId);
    return {
      loading: false,
      error: null,
      forbidden: false,
      student,
      journals: journals.items,
    };
  }, [studentId]);

  const load = useCallback(async () => {
    setData((current) => ({ ...current, loading: true, error: null }));
    try {
      setData(await fetchData());
    } catch (error) {
      setData({
        loading: false,
        error: error?.message || "Impossible de charger ce dossier.",
        forbidden: error?.status === 403,
        student: null,
        journals: [],
      });
    }
  }, [fetchData]);

  useEffect(() => {
    let active = true;
    fetchData()
      .then((result) => {
        if (active) setData(result);
      })
      .catch((error) => {
        if (active)
          setData({
            loading: false,
            error: error?.message || "Impossible de charger ce dossier.",
            forbidden: error?.status === 403,
            student: null,
            journals: [],
          });
      });
    return () => {
      active = false;
    };
  }, [fetchData]);

  return (
    <section className="teacher-student-detail student-page">
      {data.loading ? (
        <div className="teacher-detail-loading" aria-label="Chargement">
          <Skeleton />
          <Skeleton />
          <Skeleton />
        </div>
      ) : data.error ? (
        <section className="teacher-detail-error" role="alert">
          <Link to="/teacher/etudiants">
            <ArrowLeft size={16} />
            Retour aux étudiants
          </Link>
          <h1>{data.forbidden ? "Dossier non accessible" : "Erreur de chargement"}</h1>
          <p>{data.error}</p>
          {!data.forbidden && (
            <button type="button" onClick={load}>
              Réessayer
            </button>
          )}
        </section>
      ) : (
        <>
          <header className="teacher-detail-header">
            <Link to="/teacher/etudiants" className="teacher-detail-back">
              <ArrowLeft size={16} />
              Retour
            </Link>
            <p className="teacher-detail-eyebrow">DOSSIER ÉTUDIANT</p>
            <h1>{data.student.studentName}</h1>
            <p className="teacher-detail-specialty">
              {data.student.specialty}
            </p>
            <div className="teacher-detail-meta">
              <span>
                <small>Établissement</small>
                <strong>{data.student.etab}</strong>
              </span>
              <span>
                <small>Entreprise</small>
                <strong>{data.student.companyName}</strong>
              </span>
              <span>
                <small>Sujet PFE</small>
                <strong>{data.student.subjectTitle}</strong>
              </span>
            </div>
          </header>

          <div className="teacher-detail-tabs" role="tablist" aria-label="Dossier étudiant">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "journal"}
              className={activeTab === "journal" ? "active" : ""}
              onClick={() => {
                setSearchParams({}, { replace: true });
              }}
            >
              Journal
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "report"}
              className={activeTab === "report" ? "active" : ""}
              onClick={() => {
                setSearchParams({ tab: "report" }, { replace: true });
              }}
            >
              Rapport
            </button>
          </div>

          {activeTab === "journal" ? (
            <section
              className="teacher-detail-panel"
              role="tabpanel"
              aria-label="Journal"
            >
              {data.journals.length ? (
                <div className="teacher-journal-list">
                  {data.journals.map((entry) => {
                    const state = journalStatus(entry);
                    return (
                      <article
                        className="teacher-detail-card"
                        key={entry.week}
                      >
                        <header>
                          <div>
                            <h2>Semaine {weekNumber(entry.week)}</h2>
                            <p>{formatWeekRange(entry.week)}</p>
                          </div>
                          <StatusBadge status={state.code} label={state.label} />
                        </header>
                        <p className="teacher-journal-content">
                          {entry.content}
                        </p>
                        <p className="teacher-journal-submitted">
                          Soumise le {formatDate(entry.submittedAt)}
                          {entry.validated && entry.validatedAt
                            ? ` · Validée le ${formatDate(entry.validatedAt)}`
                            : ""}
                        </p>
                        {entry.comment && (
                          <div className="teacher-journal-comment">
                            <span>Commentaire de l’entreprise</span>
                            <blockquote>{entry.comment}</blockquote>
                          </div>
                        )}
                      </article>
                    );
                  })}
                </div>
              ) : (
                <EmptyState
                  title="Aucune entrée de journal"
                  message="Les entrées hebdomadaires de cet étudiant apparaîtront ici."
                />
              )}
            </section>
          ) : (
            <section
              className="teacher-detail-panel"
              role="tabpanel"
              aria-label="Rapport"
            >
              {/* NEEDS BACKEND (reports) */}
              <p className="text-sm text-[var(--muted)]" role="status">
                Le service des rapports n'est pas encore disponible.
              </p>
            </section>
          )}
        </>
      )}

    </section>
  );
}
