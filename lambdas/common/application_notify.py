"""Application notifications (docs/schema.md 4.9.2, "Notifications par rôle").

Titles and bodies are FIXED texts per type: they say that something happened and the client opens the
page designated by refType / refId (APPLICATION, "{offerId}#{studentId}"). Nothing else goes in: no
student-written content, no comment, no field value, no name, no offer title. The same text is used
for every recipient of a type. Every send is best effort: the main operation already succeeded.
"""
from .notify import create_notification

TEXTS = {
    "APPLICATION_RECEIVED": (
        "Nouvelle candidature",
        "Une nouvelle candidature a été reçue pour l'une de vos offres. "
        "Ouvrez la page des candidatures de l'offre."),
    "APPLICATION_STATUS_CHANGED": (
        "Candidature mise à jour",
        "Le statut d'une candidature a changé. Ouvrez la page de la candidature."),
}


def send(req, offer_id, student_id, recipient_id, type_, level="INFO"):
    """One notification to `recipient_id` about the application {offer_id}#{student_id}.

    A failure is logged and never raised. Returns True when the notification was written."""
    if not recipient_id:
        return False
    try:
        title, body = TEXTS[type_]
        create_notification(recipient_id, type_, title, body, "APPLICATION",
                            f"{offer_id}#{student_id}", level)
        return True
    except Exception as err:
        req.log.warn("notification_failed", offerId=offer_id, studentId=student_id, type=type_,
                     error=type(err).__name__)
        return False
