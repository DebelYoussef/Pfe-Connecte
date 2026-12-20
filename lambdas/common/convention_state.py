"""State machine helpers of a convention (docs/schema.md 4.4): who acts at each state and the sparse
index attributes that must follow the state.

Pure functions, standard library only, no AWS. EVERY write that changes the state of a Conventions
item takes its sparse attributes from `index_attributes` (no handler writes currentActorId,
stepSince, noSupervisorEtab or approvedAt by hand), so the four indexes stay coherent:

  pendingByActor  currentActorId + stepSince    present in every state but APPROVED
  stuckByEtab     etab + stepSince              present in every state but APPROVED (stepSince is the key)
  noSupervisor    noSupervisorEtab + approvedAt present only in APPROVED, without a supervisor
"""
from .enums import CONVENTION_STATE

# state the signature happens in -> (role that signs, state it leads to)
SIGN_STEPS = {
    "SUBMITTED": ("ETU", "SIGNED_STUDENT"),
    "SIGNED_STUDENT": ("ENT", "SIGNED_COMPANY"),
    "SIGNED_COMPANY": ("RESP", "APPROVED"),
}
REJECTABLE_STATES = ("SUBMITTED", "SIGNED_STUDENT", "SIGNED_COMPANY")
REOPENABLE_STATES = ("SIGNED_STUDENT", "SIGNED_COMPANY", "APPROVED")  # with frozenHash set
# Supervision statuses that mean "this student has a supervisor" (schema 4.4: noSupervisorEtab is
# removed when a supervisor is accepted or assigned).
SUPERVISED_STATUSES = ("ACCEPTED", "ASSIGNED")
INDEX_ATTRIBUTES = ("currentActorId", "stepSince", "noSupervisorEtab", "approvedAt")


def resp_actor(etab):
    return f"RESP#{etab}"


def actor_for_state(state, item):
    """The currentActorId a convention in `state` must carry (None once APPROVED).

    The student, then the company, then the responsable queue; DRAFT belongs to the responsable
    (schema 9, point 26)."""
    if state == "SUBMITTED":
        return item["studentId"]
    if state == "SIGNED_STUDENT":
        return item["companyId"]
    if state in ("SIGNED_COMPANY", "DRAFT"):
        return resp_actor(item["etab"])
    if state == "APPROVED":
        return None
    raise ValueError(f"Unknown convention state: {state}")


def index_attributes(state, item, now, approved_at=None, supervised=False):
    """The sparse attributes of `state` as ({attribute: value} to SET, [attributes] to REMOVE).

    item: anything with studentId, companyId and etab. `now` is the stepSince of a non-approved state;
    `approved_at` (default `now`) the approvedAt of APPROVED; `supervised` = the student already has an
    ACCEPTED or ASSIGNED supervision, so the convention does not enter the noSupervisor queue.
    """
    if state not in CONVENTION_STATE:
        raise ValueError(f"Unknown convention state: {state}")
    if state == "APPROVED":
        sets = {"approvedAt": approved_at or now}
        removes = ["currentActorId", "stepSince"]
        if supervised:
            removes.append("noSupervisorEtab")
        else:
            sets["noSupervisorEtab"] = item["etab"]
        return sets, removes
    return ({"currentActorId": actor_for_state(state, item), "stepSince": now},
            ["noSupervisorEtab", "approvedAt"])


def expression_parts(sets, removes, prefix="ix"):
    """DynamoDB pieces for `index_attributes`: (set clauses, remove clauses, names, values).
    Placeholders are `#{prefix}N` and `:{prefix}N`, so they never clash with the caller's."""
    names, values, set_clauses, remove_clauses = {}, {}, [], []
    for i, (attr, value) in enumerate(sets.items()):
        names[f"#{prefix}{i}"] = attr
        values[f":{prefix}{i}"] = value
        set_clauses.append(f"#{prefix}{i} = :{prefix}{i}")
    for j, attr in enumerate(removes, len(sets)):
        names[f"#{prefix}{j}"] = attr
        remove_clauses.append(f"#{prefix}{j}")
    return set_clauses, remove_clauses, names, values
