import { useCallback, useEffect, useMemo, useState } from 'react'
import { Search, UserRound } from 'lucide-react'
import LockedPage from '../../components/LockedPage'
import PageHeader from '../../components/ui/PageHeader'
import ConfirmDialog from '../../components/ui/ConfirmDialog'
import ErrorBanner from '../../components/ErrorBanner'
import StatusBadge from '../../components/ui/StatusBadge'
import Toast from '../../components/ui/Toast'
import Tooltip from '../../components/ui/Tooltip'
import useInternshipStatus from '../../hooks/useInternshipStatus'
import useReferenceData from '../../hooks/useReferenceData'
import { getUser } from '../../auth'
import { getMe, getMySupervision, listTeachers, requestSupervision } from '../../services'

function initialsFor(teacher) {
  return [teacher.firstName, teacher.lastName].filter(Boolean).map((name) => name[0]).join('').slice(0, 2).toUpperCase()
}

function getTeacherName(teacher) {
  return teacher.teacherName || [teacher.firstName, teacher.lastName].filter(Boolean).join(' ') || 'Enseignant'
}

export default function Supervisor() {
  const internship = useInternshipStatus()
  const [profile, setProfile] = useState(null)
  const [supervision, setSupervision] = useState(null)
  const [teachers, setTeachers] = useState([])
  const [nextCursor, setNextCursor] = useState(null)
  const [directoryUnavailable, setDirectoryUnavailable] = useState(false)
  const [directoryFailed, setDirectoryFailed] = useState(false)
  const [directoryRetrying, setDirectoryRetrying] = useState(false)
  const [query, setQuery] = useState('')
  const [expertiseFilter, setExpertiseFilter] = useState('')
  const [selected, setSelected] = useState(null)
  const [toast, setToast] = useState('')
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [requesting, setRequesting] = useState(false)
  const referenceData = useReferenceData()

  const loadDirectory = useCallback(async ({ etab, cursor, append = false } = {}) => {
    setDirectoryRetrying(!append)
    if (append) setLoadingMore(true)
    setDirectoryFailed(false)
    setDirectoryUnavailable(false)
    setError(null)
    try {
      const directory = await listTeachers({ etab, cursor })
      setTeachers((current) => append ? [...current, ...directory.items] : directory.items)
      setNextCursor(directory.nextCursor)
      return true
    } catch (directoryError) {
      setDirectoryFailed(true)
      const unavailable =
        directoryError?.status === 404 ||
        directoryError?.status === 0 ||
        directoryError?.code === 'NETWORK_ERROR'
      setDirectoryUnavailable(unavailable)
      if (!unavailable) setError(directoryError)
      return false
    } finally {
      setDirectoryRetrying(false)
      setLoadingMore(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    Promise.all([getMe(), getMySupervision()])
      .then(async ([me, nextSupervision]) => {
        if (!active) return
        const session = getUser() ?? {}
        const nextProfile = {
          ...me,
          ...session,
          firstName: session.firstName || me.firstName,
          lastName: session.lastName || me.lastName,
          email: session.email || me.email,
          etab: session.etab || session.institution || me.etab,
          department: session.department || me.department,
          specialty: session.specialty || me.specialty,
        }
        setProfile(nextProfile)
        setSupervision(nextSupervision)
        if (!nextSupervision || nextSupervision.status === 'DECLINED') {
          await loadDirectory({ etab: nextProfile.etab })
          if (!active) return
        }
      })
      .catch((loadError) => setError(loadError))
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [loadDirectory])

  const directoryVisible = !supervision || supervision.status === 'DECLINED'
  const expertiseOptions = useMemo(() => [...new Set(teachers.flatMap((teacher) => teacher.expertise ?? []))].sort((a, b) => a.localeCompare(b, 'fr')), [teachers])
  const matchingTeachers = useMemo(() => {
    const normalizedQuery = query.trim().toLocaleLowerCase()
    return teachers.filter((teacher) => {
      const expertise = teacher.expertise ?? []
      const haystack = `${teacher.firstName} ${teacher.lastName} ${expertise.join(' ')}`.toLocaleLowerCase()
      return (!normalizedQuery || haystack.includes(normalizedQuery))
        && (!expertiseFilter || expertise.includes(expertiseFilter))
    })
  }, [teachers, query, expertiseFilter])

  async function loadMore() {
    if (!nextCursor || !profile?.etab || loadingMore) return
    await loadDirectory({ etab: profile.etab, cursor: nextCursor, append: true })
  }

  const retryDirectory = () => {
    if (profile?.etab) void loadDirectory({ etab: profile.etab })
  }

  async function request() {
    if (!selected) return
    setRequesting(true)
    try {
      const nextSupervision = await requestSupervision(selected.userId)
      setSupervision(nextSupervision)
      setSelected(null)
      setToast(`Demande envoyée à ${getTeacherName(nextSupervision)}.`)
    } catch (requestError) {
      setError(requestError)
    } finally {
      setRequesting(false)
    }
  }

  if (internship.loading || loading) return <div className="dashboard-skeleton"><span /><span /><span /></div>
  if (internship.status !== 'approved') {
    return <LockedPage eyebrow="Suivi pédagogique" title="Mon encadrant" requirements={[{ label: 'Convention signée et approuvée', done: false }]} ctaLabel="Voir ma convention" ctaTo="/student/convention" preview={<div className="document-skeleton"><span /><span /><span /></div>} />
  }
  if (error && !profile) return <ErrorBanner title="Impossible de charger l’annuaire" message={error.message || 'Réessayez dans un instant.'} onClose={() => setError(null)} />

  const assigned = supervision?.status === 'ASSIGNED' || supervision?.status === 'ACCEPTED'
  const requested = supervision?.status === 'REQUESTED'
  const teacherName = supervision ? getTeacherName(supervision) : ''
  const institutionName =
    referenceData.institutions.find(
      (institution) =>
        institution.id === profile?.etab || institution.code === profile?.etab,
    )?.name || profile?.etab || 'votre établissement'

  return (
    <section className="student-page">
      <PageHeader eyebrow="Suivi pédagogique" title="Mon encadrant" subtitle="Un enseignant vous accompagne pendant votre stage." />
      {error && <ErrorBanner title="Action impossible" message={error.message || 'Réessayez dans un instant.'} onClose={() => setError(null)} />}
      {supervision ? (
        <article className={`supervision-card${supervision.status === 'DECLINED' ? ' declined' : ''}`}>
          <div className="teacher-avatar">{initialsFor(supervision)}</div>
          <div className="supervision-card-content">
            <div className="supervision-card-heading">
              <h2>{requested ? `Demande envoyée à ${teacherName}` : supervision.status === 'DECLINED' ? `Demande déclinée par ${teacherName}` : teacherName}</h2>
              <StatusBadge status={supervision.status} />
            </div>
            <p><strong>Établissement</strong> {supervision.etab || '—'}</p>
            <div className="offer-skills supervisor-expertise">
              {(supervision.expertise ?? []).map((item) => <span key={item}>{item}</span>)}
            </div>
            {requested && <p className="muted-copy supervisor-note">Vous serez notifié de sa réponse.</p>}
            {assigned && <p className="muted-copy supervisor-note">Seul le responsable peut modifier cette affectation.</p>}
          </div>
        </article>
      ) : (
        <div className="supervision-empty">
          <UserRound aria-hidden="true" size={20} />
          <strong>Aucun encadrant pour le moment</strong>
          <p>Choisissez un enseignant de votre établissement.</p>
        </div>
      )}
      {directoryVisible && (
        <div className="teacher-directory">
          <div className="directory-head supervisor-directory-head">
            <div><h2>Annuaire des enseignants</h2><p>Enseignants de {institutionName}.</p></div>
            <Tooltip content={directoryFailed ? "L’annuaire est indisponible." : "Rechercher par nom ou expertise"}>
              <label>
                <Search aria-hidden="true" size={16} />
                <input aria-label="Rechercher par nom ou expertise" placeholder="Rechercher par nom ou expertise" value={query} disabled={directoryFailed} onChange={(event) => setQuery(event.target.value)} />
              </label>
            </Tooltip>
          </div>
          <div className="expertise-filter-chips" aria-label="Filtrer par expertise">
            <button type="button" className={!expertiseFilter ? 'active' : ''} aria-pressed={!expertiseFilter} onClick={() => setExpertiseFilter('')}>Toutes</button>
            {expertiseOptions.map((expertise) => (
              <button type="button" className={expertiseFilter === expertise ? 'active' : ''} aria-pressed={expertiseFilter === expertise} key={expertise} onClick={() => setExpertiseFilter(expertise)}>{expertise}</button>
            ))}
          </div>
          {/* NEEDS BACKEND (supervision): the teacher directory depends on the deployed /v1/teachers route. */}
          {directoryUnavailable ? (
            <div className="supervision-empty" role="status">
              <strong>Le service d'encadrement n'est pas encore disponible.</strong>
              <Tooltip content={directoryRetrying ? 'Chargement de l’annuaire…' : 'Réessayer de charger l’annuaire.'}>
                <span className="convention-disabled-action" tabIndex={directoryRetrying ? 0 : undefined}>
                  <button className="secondary-button" type="button" disabled={directoryRetrying} onClick={retryDirectory}>
                    {directoryRetrying ? 'Chargement…' : 'Réessayer'}
                  </button>
                </span>
              </Tooltip>
            </div>
          ) : !directoryFailed && matchingTeachers.length ? (
            <div className="teachers-grid">
              {matchingTeachers.map((teacher) => (
                <article className="teacher-card" key={teacher.userId}>
                  <div className="teacher-avatar">{initialsFor(teacher)}</div>
                  <h3>{teacher.firstName} {teacher.lastName}</h3>
                  <p>{teacher.etab}</p>
                  <div className="offer-skills">{(teacher.expertise ?? []).map((item) => <span key={item}>{item}</span>)}</div>
                  <button className="hero-button" type="button" onClick={() => setSelected(teacher)}>Demander cet encadrant</button>
                </article>
              ))}
            </div>
          ) : !directoryFailed ? <p className="directory-empty">Aucun enseignant ne correspond à votre recherche.</p> : null}
          {nextCursor && !directoryFailed && (
            <div className="load-more-wrap">
              {loadingMore ? (
                <Tooltip content="Chargement des enseignants…"><span className="load-more-tooltip" tabIndex={0}><button className="secondary-button" type="button" disabled>Chargement…</button></span></Tooltip>
              ) : <button className="secondary-button" type="button" onClick={loadMore}>Charger plus</button>}
            </div>
          )}
        </div>
      )}
      {directoryVisible && <p className="muted-copy">Le responsable peut aussi vous affecter un encadrant directement.</p>}
      {selected && (
        <ConfirmDialog
          open
          title={`Demander ${selected.firstName} ${selected.lastName} ?`}
          body="Votre demande sera envoyée à cet enseignant. Vous serez notifié de sa réponse."
          confirmLabel={requesting ? 'Envoi…' : 'Envoyer la demande'}
          confirmDisabled={requesting}
          onCancel={() => setSelected(null)}
          onConfirm={request}
        />
      )}
      {toast && <Toast message={toast} onClose={() => setToast('')} />}
    </section>
  )
}
