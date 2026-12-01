# PFE Connect — DynamoDB schema (contract v1)

Source: cahier des charges finale, section 8. This file is the frozen contract for tables, keys, indexes, enums and transactions. Changes after the `contract-v1` tag need approval from all three members.

## 1. Global rules

| Rule | Value |
|---|---|
| Billing | On-demand (`PAY_PER_REQUEST`) on every table and index |
| IDs | UUID v4 strings (`uuid.uuid4()`), except composite sort keys below |
| Timestamps | ISO-8601 UTC strings, e.g. `2026-10-10T14:30:00Z` (sort lexicographically) |
| Weeks | ISO week string, e.g. `2026-W42` |
| Enums | Uppercase strings, defined once in `lambdas/common/enums.py` and reused in `openapi.yaml` |
| Reads | `GetItem` or `Query` only. No `Scan` outside `seed.py` / `teardown.py` |
| Table names | `pfe-connect-<Table>` (e.g. `pfe-connect-Users`), passed to Lambdas as env vars `TABLE_USERS`, `TABLE_OFFERS`, … |
| GSI projection | `ALL` everywhere (items are small), **except the four `Conventions` indexes**: they project `INCLUDE` the summary attributes only (every attribute except `templateSnapshot` and `values`), so a field update never rewrites the 30 KB snapshot into four indexes and `listConventions` never carries it |
| Reserved words | `status`, `state`, `name`, `type`, `year`, `timestamp`, `read` are DynamoDB reserved words: **always** use `ExpressionAttributeNames` (`#s`, `#t`, …) |
| Sparse indexes | An index key attribute that is absent = item absent from the index. Set the attribute to enter the queue, `REMOVE` it to leave |
| Writes touching several items | `transact_write_items` with `ConditionExpression` (max 100 items; our largest is about 8) |
| Authorization | Every Lambda checks the JWT role **and** that the item belongs to the caller (`studentId`, `companyId`, `teacherId`, `etab`) |
| Denormalized names | Every name returned by the API next to an id (`companyName`, `studentName`, `offerTitle`, `teacherName`, `subjectTitle`, `title` of a report) is a **snapshot** copied into the item by the operation that creates it (see the "Written by" line of each table). It is never updated when the source profile or offer changes and never joined at read time (DynamoDB has no joins). `openapi.yaml` says so on each field |
| Name format | `studentName`, `teacherName` = `{firstName} {lastName}` at copy time |
| Empty sets | DynamoDB refuses an empty `SS`: omit an empty `skills` attribute; the API returns `[]` |
| Sensitive values | The value of a field flagged `sensitive` exists only in `Conventions.values` and in the PDF. It is never written to `Notifications`, `ConventionEvents`, SNS messages, CloudWatch logs (log field keys and counts, never values), the audit trail or the public verification. Only the student, the company and the responsable of the convention can read it (`getConvention`, PDF) |
| Document hash | `documentHash` is computed by the backend only, with the canonical serialization of section 11. The frontend never hashes anything it sends; it may recompute it to verify |

## 2. Enums

| Enum | Values |
|---|---|
| Role | `ETU`, `ENT`, `ENS`, `RESP`, `ADM` |
| OfferStatus | `OPEN`, `CLOSED`, `FILLED` |
| ApplicationStatus | `PENDING`, `VIEWED`, `IN_PROGRESS`, `ACCEPTED`, `REJECTED`, `CONFIRMED`, `DECLINED`, `WITHDRAWN` |
| Active applications | `PENDING`, `VIEWED`, `IN_PROGRESS`, `ACCEPTED` (max 5 per student) |
| ConventionState | `DRAFT`, `SUBMITTED`, `SIGNED_STUDENT`, `SIGNED_COMPANY`, `APPROVED` |
| ConventionEventType | `SUBMITTED`, `FIELDS_UPDATED`, `SIGNED`, `REJECTED`, `MODIFIED`, `CORRECTED`, `RESUBMITTED`, `APPROVED` |
| SupervisionStatus | `REQUESTED`, `ACCEPTED`, `DECLINED`, `ASSIGNED` |
| ReportStatus | `UNDER_REVIEW`, `CHANGES_REQUESTED`, `VALIDATED` |
| ReportDecision | `APPROVED`, `CHANGES_REQUESTED` |
| WorkMode | `ONSITE`, `HYBRID`, `REMOTE`. Legacy offers without the attribute read as `ONSITE` |
| JournalState | `SUBMITTED`, `VALIDATED`, `CHANGES_REQUESTED`. Legacy entries without `state` read as `VALIDATED` when `validated = true`, otherwise `SUBMITTED` |
| NotificationType | `APPLICATION_RECEIVED`, `APPLICATION_STATUS_CHANGED`, `CONVENTION_SIGNATURE_REQUIRED`, `CONVENTION_REJECTED`, `CONVENTION_APPROVED`, `CONVENTION_STUCK`, `CONVENTION_READY_TO_SIGN`, `CONVENTION_SIGNED`, `CONVENTION_MODIFIED`, `CONVENTION_CORRECTED`, `CONVENTION_BLOCKED`, `SUPERVISION_REQUESTED`, `SUPERVISION_RESPONDED`, `SUPERVISION_ASSIGNED`, `JOURNAL_SUBMITTED`, `JOURNAL_VALIDATED`, `JOURNAL_CHANGES_REQUESTED`, `JOURNAL_RESUBMITTED`, `JOURNAL_MISSING`, `NO_INTERNSHIP_DEADLINE`, `REPORT_SUBMITTED`, `REPORT_REVIEWED`, `REPORT_VALIDATED`, `INSTITUTION_WITHOUT_RESPONSABLE`, `DEPARTMENT_WITHOUT_SPECIALTY`, `CONVENTION_WAITING_NO_RESPONSABLE`, `ADMIN_ACCOUNT_CREATED`, `ADMIN_ROLE_GRANTED` |
| NotificationRefType | `APPLICATION`, `CONVENTION`, `SUPERVISION`, `JOURNAL`, `REPORT`, `OFFER`, `USER`, `INSTITUTION` |
| NotificationLevel | `INFO`, `WARNING`. Optional on a notification, absent = `INFO` |
| Issue kind (`Reference` ISSUE) | `INSTITUTION_WITHOUT_RESPONSABLE`, `DEPARTMENT_WITHOUT_SPECIALTY`, `CONVENTION_WAITING_NO_RESPONSABLE` (same strings as the three matching `NotificationType` values) |
| TemplateFieldType | `text`, `email`, `phone`, `date`, `number`, `textarea` (lowercase, as in the API) |
| TemplateFieldSource | `STATIC`, `AUTO`, `STUDENT`, `COMPANY` |
| AutoBinding | `student.fullName`, `student.firstName`, `student.lastName`, `student.email`, `student.specialty`, `student.department`, `student.gouvernorat`, `institution.name`, `company.name`, `company.contactName`, `company.email`, `offer.title`, `offer.durationWeeks`, `offer.gouvernorat`, `offer.workMode` |
| SignatoryRole | `ETU`, `ENT`, `RESP` (signature order) |
| ConventionPdfKind | `FINAL`, `PREVIEW` |

The first 23 `NotificationType` values (`APPLICATION_RECEIVED` to `REPORT_VALIDATED`, in the order of the table) are the user-facing types (per role in 4.9.2); the last five are for administrators (see 4.9.1). New in this change: `CONVENTION_READY_TO_SIGN`, `CONVENTION_SIGNED`, `CONVENTION_MODIFIED`, `CONVENTION_CORRECTED`, `CONVENTION_BLOCKED` (`CONVENTION_REJECTED` and `CONVENTION_APPROVED` already existed; `CONVENTION_SIGNATURE_REQUIRED` and `CONVENTION_STUCK` keep their names). Align them with what `notifier` really emits before merging. `AutoBinding`, `TemplateFieldType`, `TemplateFieldSource`, `SignatoryRole` and `ConventionPdfKind` are added to `lambdas/common/enums.py` and reused in `openapi.yaml`. Older additions: `WorkMode` and `JournalState`.

## 3. Lambda functions (referenced below)

| Lambda | Trigger | Responsibilities |
|---|---|---|
| `auth` | API | login, `/me` (profile extras `bio` and `links` included), teacher expertise, **student CV lifecycle**: `POST /v1/me/cv-upload-url` (presigned POST on the fixed key), `POST /v1/me/cv/confirm`, `GET /v1/me/cv-url`, `DELETE /v1/me/cv`. Reads and writes `Applications` for `cvAvailable` only (confirm and delete). Needs `s3:GetObject`, `PutObject`, `DeleteObject` on `cvs/*` (section 12.1) |
| `offers` | API | List and CRUD of offers. Writes the snapshot `companyName` and the default `workMode` at creation, filters by `workMode`, recommendations endpoint |
| `recommender` | batch + trigger | |
| `applications` | API | Apply (copies the snapshot fields, `cvAvailable` from `Users.cvUploadedAt`), status actions (**`confirm` runs the Confirm transaction of section 6: it reads the current template and builds the convention snapshot with the shared module `common/convention_doc.py`**), received applications of an offer (marks `PENDING` as `VIEWED`), **`GET /v1/applications/summary`** (read-only counters, no `VIEWED`), **`GET /v1/applications/{offerId}/{studentId}/cv-url`** (presigned URL of the student's current CV for the offer's company, key derived, 404 `CV_NOT_FOUND`), **`GET /v1/applications/{offerId}/{studentId}/profile`** (candidate profile for the offer's company: read-only, no `VIEWED`, no write) |
| `conventions` | API | Structured template (`GET` and `PUT /v1/templates/convention`) and deadline settings (the deadline `GET` is readable by `ETU` and `RESP`; `PUT` stays `RESP`). Conventions: list, get with audit trail, **`PUT /fields`**, **`POST /sign`**, **`POST /request-modification`**, **`PUT /{id}`** (RESP correction), **`POST /reject`**, **`POST /submit`**, **`GET /pdf-url`**. Uses `common/convention_doc.py` (validation by field type, completion, canonical hash). **Generates the PDFs (FINAL at approval, PREVIEW on demand) and therefore needs the PDF layer** (section 10). 512 MB, 15 s timeout |
| `supervision` | API | Request and assign copy the snapshot fields. **`GET /v1/students/me/supervision`** (student reads own record) |
| `journals` | API | Weekly entries with the `JournalState` machine: save, validate, **request changes** |
| `reports` | API | Upload URL (optional `title`), pending list, **`scope=all` list** (latest version per student through `byCompany` / `byTeacher`), review decisions, PDF URL |
| `report-ingest` | S3 event | Creates the report version, reads the title from the S3 object metadata and copies the snapshot fields (student, company, teacher, offer) |
| `notifier` | SNS | SNS → Notifications (the only writer of `Notifications` items; bodies never contain user-written content or field values, see 4.9.2). The SNS message of a convention event carries the convention id, the event type and recipient ids, never a field value |
| `notifications` | API | List, mark one read, **mark all read** |
| `reminders` | EventBridge | Reads `Conventions.stuckByEtab` (reads the summary attributes only): publishes `CONVENTION_STUCK` to the RESP and `CONVENTION_BLOCKED` to the student or company that holds `currentActorId`. Other reminders as before |
| `verify` | API (public) | Reads one `Conventions` item with a `ProjectionExpression` limited to `state`, `shortRef`, `approvedAt`, `etab` (it never loads `values` or `templateSnapshot`) and the institution name in `Reference` (`ETAB`) |
| `admin` | API (ADM) | Users: list (4 access paths), create (same transaction as signup), patch (whitelist, own-role rule). Overview counts and worklist. Institution list, with optional `include=counts`. Institutions, departments and specialties (writes to `Reference`). After any change to a user, institution, department or specialty it invokes `config_health` asynchronously. Publishes `ADMIN_ACCOUNT_CREATED` and `ADMIN_ROLE_GRANTED` to SNS for the other admins |
| `reference` (new) | API (public, `security: []`, throttled like `verify`) | Read-only `GET /v1/reference/institutions`, `/departments`, `/specialties`. Reads `Reference` only |
| `config_health` (new) | EventBridge, once a day + asynchronous invocation by `admin`. **No API route** | Runs the three configuration checks (4.9.1), creates and deletes `ISSUE` items in `Reference`, publishes one SNS message per newly opened issue for `notifier` |

## 4. Tables

### 4.1 Users
**Key:** PK `userId` (S)

| Attribute | Type | Notes |
|---|---|---|
| `email` | S | Lowercased. Uniqueness is enforced by an `EMAIL` item in `Reference` (see 4.12), written in the same transaction as the user |
| `passwordHash` | S | PBKDF2-SHA256 |
| `role` | S | Role enum |
| `etab` | S | Institution id (from `Reference`). Companies and administrators: omit |
| `firstName`, `lastName` | S | |
| `department`, `specialty` | S | ETU |
| `skills` | SS | Normalized: lowercase, no accents. ETU |
| `gouvernorat` | S | ETU |
| `cvKey` | S | **Deprecated, no longer written.** The CV key is derived (`cvs/{userId}/cv.pdf`, section 12.1). `POST /v1/me/cv/confirm` removes the attribute from legacy items. Never returned by the API |
| `bio` | S | All roles. 0 to 500 characters (NFC, line endings `\n`, trimmed). Omit the attribute when empty; the API returns `""` |
| `links` | M | All roles. `{ linkedin, github, portfolio }`, each key optional (S, https, at most 200 characters, host lowercased). A removed link is removed from the map; omit the attribute when the map is empty; the API returns `{}`. Updated key by key (`SET links.#k`, `REMOVE links.#k`) |
| `cvFileName` | S | ETU. Original file name, sanitized, 1 to 150 characters. Set by `confirm`, removed by `delete` |
| `cvSize` | N | ETU. Size in bytes (1 to 5242880) |
| `cvUploadedAt` | S | ETU. S3 last-modified time at confirmation. **It is what says "this student has a CV"**: no `cvUploadedAt` = no CV, whatever S3 holds |
| `expertise` | SS | ENS |
| `companyName` | S | ENT |
| `activeCount` | N | ETU. Number of active applications, 0..5 |
| `conventionId` | S | ETU. Set at confirmation |
| `stageEtab` | S | ETU, **sparse**. = `etab`, set when the convention is approved |
| `lastJournal` | S | ETU, with `stageEtab`. Initialized to the approval date, updated on each journal entry |
| `sansStageEtab` | S | ETU, **sparse**. = `etab` while no internship is confirmed, removed at confirmation |
| `createdAt` | S | Sort key of `byRole` and `allByCreatedAt` |
| `gsiAll` | S | Constant `"ALL"`, set on **every** user (signup, admin creation, seed). Partition key of `allByCreatedAt` |

| GSI | Key | Serves |
|---|---|---|
| `byEtabRole` | PK `etab`, SK `role` | Teachers of an institution (filter by `expertise` in code) |
| `internsByLastJournal` | PK `stageEtab`, SK `lastJournal` | Interns with no journal for 2 weeks |
| `noInternshipByEtab` | PK `sansStageEtab` | Students without internship near the deadline |
| `byRole` (new) | PK `role`, SK `createdAt` | Admin list by role, count by role, all `ADM` users |
| `allByCreatedAt` (new) | PK `gsiAll` (= `ALL`), SK `createdAt` | Admin list with no filter, accounts of the last 7 days |

**Queries served by the new indexes**

| Query | Index and condition |
|---|---|
| Admin list by role | `byRole`, `role = :r`, newest first |
| Admin list by role and institution | `byEtabRole`, `etab = :e AND role = :r` |
| Admin list with no filter | `allByCreatedAt`, `gsiAll = "ALL"`, newest first |
| Accounts created in the last 7 days | `allByCreatedAt`, `gsiAll = "ALL" AND createdAt >= :now-7d`, `Select=COUNT` |
| Count users by role | `byRole`, one `Select=COUNT` query per role (5 queries), follow `LastEvaluatedKey` |
| Find all `ADM` users (to notify them) | `byRole`, `role = "ADM"` |

Administrators have **no `etab`**, so they are absent from `byEtabRole` (sparse by construction): that index cannot list or find them, which is why `byRole` exists. `allByCreatedAt` uses a single constant partition: fine at our scale (same reasoning as `openByRegion`).

**Deployment:** adding GSIs and the `gsiAll` attribute to the existing `Users` table requires a **teardown, deploy and seed** (existing items have no `gsiAll`, so they would never enter `allByCreatedAt`).

**Read:** all Lambdas (authorizer lookup, ownership checks), `applications` (Apply and candidate profile read `cvUploadedAt`, `cvFileName`, `cvSize`, `bio`, `links`, `skills`, names), `config_health` (`byEtabRole` for RESP, `byRole` for ADM). **Write:** `auth` (signup, profile, **CV confirm and delete**), `applications` (`activeCount`), `conventions` (`stageEtab`, `conventionId`), `journals` (`lastJournal`), `admin`.

No new index: no teardown is required for this change (section 12.5).

### 4.2 Offers
**Key:** PK `offerId` (S)

| Attribute | Type | Notes |
|---|---|---|
| `companyId` | S | |
| `companyName` | S | **Snapshot** of `Users.companyName` of the creating company, copied by `offers` on `POST /v1/offers`. Not updated when the profile changes (`PUT /v1/me`) |
| `title`, `description` | S | |
| `keywords` | SS | Normalized |
| `skills` | SS | Normalized |
| `gouvernorat` | S | |
| `durationWeeks` | N | |
| `workMode` | S | WorkMode. Written by `offers` on `POST` (default `ONSITE` when omitted) and changeable by `PATCH`. A legacy item without the attribute reads as `ONSITE` |
| `status` | S | OfferStatus |
| `gouvernoratCreatedAt` | S | `{gouvernorat}#{createdAt}` |
| `similar` | L | `[{subjectId, score}]` computed at publication, warning only |
| `createdAt` | S | |

| GSI | Key | Serves |
|---|---|---|
| `byCompany` | PK `companyId`, SK `createdAt` | Offers of a company, and the offer list of the application summary |
| `openByRegion` | PK `status`, SK `gouvernoratCreatedAt` | Open offers (`status = OPEN`), filtered by gouvernorat (`begins_with`). One partition is fine at our scale |

**`workMode` filter.** No index: `GET /v1/offers?workMode=X` adds a `FilterExpression` to the `openByRegion` query (or the `byCompany` query for an `ENT`). `ONSITE` uses `attribute_not_exists(workMode) OR workMode = :w` so legacy items match. A filtered page can hold fewer than `limit` items: the Lambda keeps querying until `limit` items or the end of the index (same as for the gouvernorat filter).

**Read:** `offers`, `applications` (apply copies `title` and `companyName`; cv-url ownership check), `recommender`. **Write:** `offers`.

### 4.3 Applications
**Key:** PK `studentId` (S), SK `offerId` (S)

| Attribute | Type | Notes |
|---|---|---|
| `companyId` | S | Copied from the offer (ownership check without extra read) |
| `status` | S | ApplicationStatus |
| `offerTitle` | S | **Snapshot** of `Offers.title`. For the student's list |
| `companyName` | S | **Snapshot** of `Offers.companyName`. For the student's list |
| `studentName` | S | **Snapshot** `{firstName} {lastName}` of the student. For the company's list |
| `specialty` | S | **Snapshot** of `Users.specialty`. Company's list |
| `skills` | SS | **Snapshot** of `Users.skills`. Company's list. Omitted when the student has none |
| `gouvernorat` | S | **Snapshot** of `Users.gouvernorat`. Company's list |
| `etab` | S | **Snapshot** of `Users.etab` (institution id). Company's list |
| `cvAvailable` | BOOL | Set by **Apply** from `Users.cvUploadedAt` (true when it exists). Kept in step **on the active applications only** by `auth` (conditional updates below). Applications that are no longer active keep their last value. Company's list. `cv-url` reads the profile live and remains the authority |
| `createdAt`, `updatedAt` | S | |
| `viewedAt` | S | Set on first company read (`GET /v1/offers/{id}/applications`) |

The company must **never** receive the student's e-mail or phone through `Applications` or the candidate profile: neither is copied into `Applications`, and the API schema has no such field.

**Conditional updates on `cvAvailable`** (Lambda `auth`, inside the CV transactions of section 6; the 5-application cap bounds them to 5 items):

| When | Items | Update | Condition |
|---|---|---|---|
| `POST /v1/me/cv/confirm` | the student's applications in an active status, read just before by `Query` on `studentId` with `FilterExpression #s IN (PENDING, VIEWED, IN_PROGRESS, ACCEPTED)` | `SET cvAvailable = :true` (`updatedAt` untouched) | `attribute_exists(studentId) AND #s IN (:p, :v, :i, :a)` |
| `DELETE /v1/me/cv` | same | `SET cvAvailable = :false` | same |
| Apply (existing transaction) | the new application | put with `cvAvailable` = `Users.cvUploadedAt` exists | existing conditions |

**Written by:** `applications`, in the **Apply** transaction (section 6) (the Lambda reads the `Offers` item (`companyId`, `title`, `companyName`) and the student's `Users` item (name, `specialty`, `skills`, `gouvernorat`, `etab`, `cvUploadedAt`) just before the transaction; if an offer has no `companyName` (legacy), it falls back to `GetItem` on the company's `Users` item); `auth` (`cvAvailable` only, CV confirm and delete).

| GSI | Key | Serves |
|---|---|---|
| `byOffer` | PK `offerId`, SK `studentId` | Applications received for an offer; per-offer `COUNT` of the summary |

**Read/write:** `applications`, `auth` (`cvAvailable`). **Read:** `recommender` (exclude already-applied offers), `applications` (candidate profile: one `GetItem`).

### 4.4 Conventions
**Key:** PK `conventionId` (S, random UUID, also the public QR id)

| Attribute | Type | Notes |
|---|---|---|
| `studentId`, `companyId`, `offerId`, `etab` | S | |
| `studentName`, `companyName`, `offerTitle` | S | **Snapshots** for the convention summary, copied in the **Confirm** transaction from the confirmed `Applications` item. Not updated afterwards |
| `state` | S | ConventionState |
| `templateVersion` | N | Version of the template used at creation |
| `templateSnapshot` | M | Full copy of the template (`etab`, `version`, `createdAt`, `header`, `title`, `sections`, `articles`, `signatories`, `footer`) read just before the Confirm transaction. STATIC values live here. Only `correctConvention` rewrites it (STATIC values and articles), never the party fields |
| `values` | M | `{ fieldKey: string }` for STUDENT and COMPANY fields and the **resolved AUTO values**. Created at confirmation with the AUTO values and no party key; a missing key means empty. Written key by key (`SET #v.#k = :x`, `REMOVE` to clear) |
| `completion` | M | `{student: {done, total}, company: {done, total}, complete}`: REQUIRED STUDENT and COMPANY fields only (`done` = non-empty value). `total` is fixed at creation; `done` and `complete` are recomputed by every fields write |
| `documentHash` | S | SHA-256 of the canonical serialization (section 11) of the snapshot plus the resolved values. Recomputed by every write that changes content |
| `frozenHash`, `frozenAt` | S | **Absent until the first signature**, then `frozenHash = documentHash`. Removed by `reject` and `request-modification` |
| `signatures` | L | `[{role, signerId, signedAt, hash}]` in signing order, `hash` = `documentHash` signed. Empty list when none |
| `pdfKey`, `pdfSha256` | S | **Deprecated, no longer written** (contract-v1). Signatures are bound to `documentHash`; previews are not tracked on the item |
| `finalPdfKey`, `finalSha256` | S | Final copy (`final/{conventionId}.pdf`) with signatures table, QR code and hash. `finalSha256` = SHA-256 of the PDF bytes. Set at `APPROVED`, removed by a modification request |
| `shortRef` | S | `PFE-{year}-{4-digit sequence per institution}`, assigned at the **first** approval (counter in `Reference`, 4.12) and kept if the convention is reopened |
| `currentActorId` | S | **Sparse.** Student id, company id, or `RESP#{etab}` (the student, then the company, then the responsable; **also in `DRAFT`**, where the responsable must correct and resubmit). Removed at `APPROVED` |
| `stepSince` | S | Timestamp of the current step: set on every state change, **not** on field updates. With `currentActorId` and `stuckEtab` |
| `rejectionReason` | S | Mandatory on reject |
| `noSupervisorEtab` | S | **Sparse.** = `etab`, set at `APPROVED` (unless the student already has an `ASSIGNED` supervision), removed when a supervisor is accepted or assigned and by a modification request |
| `approvedAt` | S | Removed by a modification request |
| `createdAt` | S | |

| GSI | Key | Projection | Serves |
|---|---|---|---|
| `byCompany` | PK `companyId` | `INCLUDE` summary | Conventions of a company |
| `pendingByActor` | PK `currentActorId`, SK `stepSince` | `INCLUDE` summary | Conventions waiting for an actor (student, company, or `RESP#{etab}` for `SIGNED_COMPANY` and `DRAFT`) |
| `stuckByEtab` | PK `etab`, SK `stepSince` | `INCLUDE` summary | Conventions blocked more than 5 days (sparse: only non-approved) |
| `noSupervisor` | PK `noSupervisorEtab`, SK `approvedAt` | `INCLUDE` summary | Approved conventions without supervisor |

`INCLUDE` summary = `studentId`, `companyId`, `offerId`, `etab`, `studentName`, `companyName`, `offerTitle`, `state`, `templateVersion`, `completion`, `documentHash`, `frozenHash`, `frozenAt`, `signatures`, `finalSha256`, `shortRef`, `currentActorId`, `stepSince`, `rejectionReason`, `noSupervisorEtab`, `approvedAt`, `createdAt`. `stuckByEtab` is keyed on `etab` + `stepSince`: drop both `currentActorId` and `stepSince` on approval so the item leaves both sparse indexes, and set them again when an approved convention is reopened.

**Item size.** Snapshot plus values stay well under the 400 KB limit: the realistic template is 15 to 30 KB (12 articles of legal text, about 40 fields) and the values about 5 KB. The limits that guarantee it are enforced with a 400 `VALIDATION_ERROR`: a template over 100 KB serialized (UTF-8) or with more than 80 fields is refused by `PUT /v1/templates/convention`, and a `values` map over 100 KB is refused by `PUT /fields`. Worst case about 100 KB + 100 KB + signatures, still under half of the limit.

**Visibility.** `values` (sensitive fields included) and `templateSnapshot` are returned by `getConvention` only, to the student, the company and the responsable of that convention (the three signatories). `listConventions` never returns them. Any Lambda other than `conventions` and `applications` that reads a `Conventions` item (`supervision`, `journals`, `reports`, `report-ingest`, `reminders`, `verify`) must use a `ProjectionExpression` without `values` and `templateSnapshot`.

**Written by:** `applications` (Confirm, which creates the item), `conventions` (every other write), `supervision` (removes `noSupervisorEtab`). **Read:** `conventions`, `verify` (public fields only, see 3), `reminders`, `supervision`.

### 4.5 ConventionEvents
**Key:** PK `conventionId` (S), SK `timestamp#type` (S, e.g. `2026-10-10T14:30:00.123Z#SIGNED`). Event timestamps carry **milliseconds** because the student and the company can write in parallel; every put uses `attribute_not_exists(conventionId)`, and a collision makes the transaction fail and retry.

| Attribute | Type | Notes |
|---|---|---|
| `type` | S | ConventionEventType |
| `actorId`, `actorRole` | S | `actorRole` is the party |
| `fromState`, `toState` | S | |
| `pdfSha256` | S | `documentHash` signed (for `SIGNED` and `APPROVED`). Name kept from contract-v1 |
| `reason` | S | `REJECTED` (mandatory) and `MODIFIED` (optional). Written by the actor, shown only in the audit trail, never copied to a notification |
| `fieldCount` | N | `FIELDS_UPDATED` only: number of fields whose value changed |
| `oldHash`, `newHash` | S | `MODIFIED`: `oldHash` = the frozen hash cancelled. `CORRECTED`: hash before and after. Full SHA-256 hex, clients may show the first 8 characters |

| Event | Written by | Content |
|---|---|---|
| `SUBMITTED` | Confirm | `toState = SUBMITTED` |
| `FIELDS_UPDATED` | `PUT /fields` | `actorRole` and `fieldCount` only |
| `SIGNED` | `POST /sign` | `pdfSha256` (a final signature by the RESP writes `SIGNED` then `APPROVED`) |
| `REJECTED` | `POST /reject` | `reason`, `toState = DRAFT` |
| `MODIFIED` | `POST /request-modification` | `actorRole`, `oldHash`, optional `reason`, `toState = DRAFT` |
| `CORRECTED` | `PUT /{id}` | `oldHash`, `newHash` |
| `RESUBMITTED` | `POST /submit` | `toState = SUBMITTED` |
| `APPROVED` | `POST /sign` by the RESP | `pdfSha256`, `toState = APPROVED` |

**An event never contains a field value**, not even a changed key name for sensitive fields (only the count).

**Write (append only):** `applications` (Confirm), `conventions`. **Read:** `conventions` (audit endpoint).

### 4.6 Supervisions
**Key:** PK `studentId` (S): one supervision record per student

| Attribute | Type | Notes |
|---|---|---|
| `teacherId` | S | |
| `status` | S | SupervisionStatus |
| `etab` | S | |
| `studentName` | S | **Snapshot** `{firstName} {lastName}` of the student |
| `specialty` | S | **Snapshot** of the student's `Users.specialty` |
| `teacherName` | S | **Snapshot** `{firstName} {lastName}` of the teacher |
| `subjectTitle` | S | **Snapshot** of the title of the student's offer (`Conventions.offerTitle`) |
| `companyName` | S | **Snapshot** (`Conventions.companyName`) |
| `requestedAt`, `respondedAt` | S | |
| `assignedBy` | S | Responsable id when `ASSIGNED` |

**Written by:** `supervision`, in `POST /v1/supervision/request` and in `assign` (both create or overwrite the record, so both copy the five snapshot fields). Sources: the student's and the teacher's `Users` items, and the student's `Conventions` item (`Users.conventionId`, `GetItem`). A decline is overwritten by the student's next request, which copies the snapshots again (no history kept; add an event log later if needed). `respond` does not touch the snapshots.

| GSI | Key | Serves |
|---|---|---|
| `byTeacher` | PK `teacherId`, SK `status` | Requests of a teacher (`status = REQUESTED`) and their supervised students (`ACCEPTED`, `ASSIGNED`) |

**Read/write:** `supervision` (including `GET /v1/students/me/supervision`: `GetItem` by the caller's `studentId`). **Read:** `journals`, `reports` (is this teacher the supervisor? teacher name), `report-ingest`, `reminders`.

### 4.7 Journals
**Key:** PK `studentId` (S), SK `week` (S, `2026-W42`)

| Attribute | Type | Notes |
|---|---|---|
| `content` | S | |
| `submittedAt` | S | Time of the last save by the student |
| `state` | S | JournalState. Reserved word: `#s` |
| `validated` | BOOL | Kept for compatibility. **Invariant: `true` if and only if `state = VALIDATED`** (always written together with `state`) |
| `validatedBy`, `validatedAt`, `comment` | S | Company validation (`comment` is the optional validation comment) |
| `changeRequest` | M | `{comment (S), requestedAt (S)}`. **Present only while `state = CHANGES_REQUESTED`** |
| `changeHistory` | L | `[{comment, requestedAt, resolvedAt}]`, oldest first. Written as an empty list on creation |

**State machine** (every write carries a `ConditionExpression` on `#s`)

| From | Action (Lambda `journals`) | Actor | To | Effect |
|---|---|---|---|---|
| no item | `PUT /v1/journals/{week}` | ETU | `SUBMITTED` | Put with `attribute_not_exists(studentId)`, `validated = false`, `changeHistory = []` |
| `SUBMITTED` | `PUT /v1/journals/{week}` | ETU | `SUBMITTED` | `content`, `submittedAt` replaced |
| `SUBMITTED` | `POST .../validate` | ENT | `VALIDATED` | `validated = true`, `validatedBy`, `validatedAt`, `comment` |
| `SUBMITTED` | `POST .../request-changes` | ENT | `CHANGES_REQUESTED` | `changeRequest` set, `validated` stays `false` |
| `CHANGES_REQUESTED` | `PUT /v1/journals/{week}` | ETU | `SUBMITTED` | `content`, `submittedAt` replaced; `changeHistory` gets `{comment, requestedAt, resolvedAt = now}`; `changeRequest` removed |
| `CHANGES_REQUESTED` | `validate` or `request-changes` | ENT | unchanged | 409 `JOURNAL_NOT_SUBMITTED` |
| `VALIDATED` | `PUT`, `validate`, `request-changes` | any | unchanged | 409 (`JOURNAL_VALIDATED` for `PUT`, `JOURNAL_NOT_SUBMITTED` for the two company actions) |

Legacy items (no `state`, no `changeHistory`) read as `VALIDATED` or `SUBMITTED` from `validated`, with an empty history; the first write sets all the new attributes.

**Resubmission needs a read-then-write.** `list_append` cannot read `changeRequest` inside the same `UpdateExpression`, so `journals` does `GetItem`, builds the history entry from `changeRequest`, then `UpdateItem` with `ConditionExpression #s = :cr AND changeRequest.requestedAt = :ra`. A concurrent change makes the condition fail, answered 409.

**Ownership of `request-changes` and `validate`:** `Users` `GetItem` of the student, `conventionId`, `Conventions` `GetItem`, `companyId` equals the caller (403 otherwise). 404 when the `Journals` item does not exist.

**Read/write:** `journals`. `Users.lastJournal` is still updated on every student save, as today.

### 4.8 Reports
**Key:** PK `studentId` (S), SK `version` (N, starts at 1)

| Attribute | Type | Notes |
|---|---|---|
| `s3Key`, `sha256` | S | Written by `report-ingest` |
| `title` | S | Optional. Given by the student in `createReportUploadUrl`, read by `report-ingest` from the S3 object metadata (see below). Absent when none was given |
| `studentName` | S | **Snapshot** `{firstName} {lastName}`, copied by `report-ingest` from the student's `Users` item |
| `companyName`, `offerTitle` | S | **Snapshots** copied by `report-ingest` from the student's `Conventions` item (`companyName`, `offerTitle`) |
| `teacherName` | S | **Snapshot** copied by `report-ingest` from `Supervisions.teacherName` |
| `status` | S | ReportStatus |
| `companyId`, `teacherId` | S | Reviewers, copied from the convention and supervision. **Always set**: the two new indexes are keyed on them |
| `companyDecision`, `teacherDecision` | S | ReportDecision, absent until decided |
| `companyComment`, `teacherComment` | S | Mandatory for `CHANGES_REQUESTED` |
| `pendingCompanyId` | S | **Sparse.** = `companyId` until the company decides |
| `pendingTeacherId` | S | **Sparse.** = `teacherId` until the teacher decides |
| `submittedAt` | S | |

| GSI | Key | Serves |
|---|---|---|
| `pendingForCompany` | PK `pendingCompanyId`, SK `submittedAt` | Reports a company must review (`scope=pending`) |
| `pendingForTeacher` | PK `pendingTeacherId`, SK `submittedAt` | Reports a teacher must review (`scope=pending`) |
| `byCompany` (new) | PK `companyId`, SK `submittedAt` | All versions of all the company's interns (`scope=all`) |
| `byTeacher` (new) | PK `teacherId`, SK `submittedAt` | All versions of all the teacher's supervised students (`scope=all`) |

**Latest version per student (`scope=all`).** The index holds every version, not the latest only, so the Lambda does the selection: it queries `byCompany` or `byTeacher` in descending `submittedAt`, following `LastEvaluatedKey` to the end of the partition, keeps the highest `version` per `studentId`, sorts by `submittedAt` descending and paginates the result in memory (the opaque cursor is the offset in that list, recomputed on each call). **Cost:** one `Query` reads every version of every student of the caller (about 1 to 3 versions per student here), and each report version now costs four GSI writes instead of two plus double the index storage. Acceptable at our scale; if a student could submit dozens of versions, add a sparse `latest` attribute removed from the previous version in the same transaction.

**How `title` travels.** `POST /v1/students/me/report-upload-url` accepts `{ title }` (1 to 200 characters). The `reports` Lambda adds the form field `x-amz-meta-title` to the presigned POST (UTF-8 title, **percent-encoded** because S3 metadata is ASCII) and pins it with a `{"x-amz-meta-title": value}` condition in the policy, so the client cannot alter it. The S3 event carries no metadata, so `report-ingest` calls `head_object` on the key, reads `Metadata["title"]`, decodes it and writes `title` on the new version. The encoded value must stay under 1500 bytes (S3 allows 2 KB of metadata in total); longer is a 400 `VALIDATION_ERROR`.

A new version is a **new item** with fresh `pending*` attributes, so decisions reset by construction. Previous versions stay for audit.

**Write:** `report-ingest` (create), `reports` (decisions). **Read:** `reports`.

### 4.9 Notifications
**Key:** PK `userId` (S), SK `createdAt#id` (S)

| Attribute | Type | Notes |
|---|---|---|
| `type`, `title`, `body` | S | `type` is a `NotificationType`. **`title` and `body` are fixed texts per type and NEVER contain user-written content** (comments, names, titles, any field value); they only say that something happened and the client opens the page designated by `refType` and `refId`. System-generated values such as an ISO week may appear |
| `refType`, `refId` | S | `refType` is a `NotificationRefType`. e.g. `CONVENTION`, `<conventionId>`. Composite ids: `APPLICATION` = `{offerId}#{studentId}`, `JOURNAL` = `{studentId}#{week}`, `REPORT` = `{studentId}#{version}` |
| `level` | S | Optional, `INFO` or `WARNING`. Absent = `INFO`. Meaning: `WARNING` = the recipient has to act or something is late or misconfigured |
| `read` | BOOL | Reserved word: `#r` |
| `ttl` | N | Optional, epoch seconds (90 days), enable DynamoDB TTL on this attribute |

**Mark all read** (`POST /v1/notifications/read-all`): `Query` on `userId` with `FilterExpression #r = :false`, then one `UpdateItem` per item with `ConditionExpression #r = :false` (idempotent, a lost race counts as 0). The 90-day TTL bounds the partition. The number of updated items is returned.

**Write:** `notifier` (create), `notifications` (mark read, mark all read). **Read:** `notifications`.

#### 4.9.1 Notifications des administrateurs

| `type` | `refType` / `refId` | `level` | Trigger |
|---|---|---|---|
| `INSTITUTION_WITHOUT_RESPONSABLE` | `INSTITUTION` / institution id | `WARNING` | An institution has no `RESP` (`Users.byEtabRole`, `etab`, `RESP`, empty). Detected by the daily `config_health` check and after admin changes (RESP moved or role changed, institution created) |
| `DEPARTMENT_WITHOUT_SPECIALTY` | `INSTITUTION` / department id (`{etabId}#{deptId}`) | `WARNING` | A department has no `SPECIALTY` item (`Reference` query `SPECIALTY`, prefix `{departmentId}#`, empty). Same two triggers (department or specialty created or changed) |
| `CONVENTION_WAITING_NO_RESPONSABLE` | `CONVENTION` / `conventionId` | `WARNING` | A convention waits in `pendingByActor` for `RESP#{etab}` while that institution has no `RESP`. Same two triggers |
| `ADMIN_ACCOUNT_CREATED` | `USER` / id of the new admin | `INFO` | An `ADM` account is created through `POST /v1/admin/users`. Sent to the **other** admins (not the creator, not the new account) |
| `ADMIN_ROLE_GRANTED` | `USER` / id of the promoted user | `INFO` | `PATCH /v1/admin/users/{id}` changes a role **to** `ADM`. Sent to the **other** admins (not the caller, not the promoted user) |

The three "issue" types go to **every** `ADM` user (`Users.byRole`), once per issue (dedupe rule in 4.12). The "issue" types are checked daily by `config_health` (EventBridge) and re-checked right after admin changes (the `admin` Lambda invokes `config_health` asynchronously). Producers (`config_health`, `admin`) publish to SNS with the recipient ids; `notifier` writes the `Notifications` items.

#### 4.9.2 Notifications par rôle

All the types below are written by `notifier` after an SNS message from the producing Lambda, which sends explicit recipient ids. **Rule: a notification body never contains user-written content.** No comment, name, offer title or report title is ever copied into `title` or `body`: the text is fixed per type and the page shows the content. Levels: `WARNING` when the recipient must act or something is late, otherwise `INFO`. The convention, reminder and `APPLICATION_*` rows describe flows that exist already; their recipients are the ones assumed here and must be aligned with the real `notifier` (Points to confirm).

**ETU (student)**

| `type` | Who receives it | `refType` / `refId` | `level` | Producing action |
|---|---|---|---|---|
| `APPLICATION_STATUS_CHANGED` | The student of the application | `APPLICATION` / `{offerId}#{studentId}` | `INFO` | `updateApplicationStatus` by the company (`in_progress`, `accept`, `reject`). Not sent for the automatic `PENDING` to `VIEWED` |
| `CONVENTION_SIGNATURE_REQUIRED` | The student | `CONVENTION` / `conventionId` | `WARNING` | `confirm` (convention created, fill your fields and sign), `resubmitConvention` |
| `CONVENTION_REJECTED` | The student | `CONVENTION` / `conventionId` | `WARNING` | `rejectConvention` by the company or the responsable |
| `CONVENTION_READY_TO_SIGN` | The student, when an update by the company makes `completion.complete` true while the state is `SUBMITTED` | `CONVENTION` / `conventionId` | `WARNING` | `updateConventionFields` by the company |
| `CONVENTION_SIGNED` | The student, when the company signs | `CONVENTION` / `conventionId` | `INFO` | `signConvention` by the company |
| `CONVENTION_MODIFIED` | The student, when the company asked for the modification | `CONVENTION` / `conventionId` | `INFO` | `requestConventionModification` by the company |
| `CONVENTION_CORRECTED` | The student | `CONVENTION` / `conventionId` | `INFO` | `correctConvention` by the responsable |
| `CONVENTION_APPROVED` | The student | `CONVENTION` / `conventionId` | `INFO` | `signConvention` by the responsable (final approval) |
| `CONVENTION_BLOCKED` | The student when `currentActorId` is the student for more than 5 days | `CONVENTION` / `conventionId` | `WARNING` | `reminders` (`stuckByEtab`) |
| `SUPERVISION_RESPONDED` | The student | `SUPERVISION` / `studentId` | `INFO` | `respondToSupervision` (accepted or declined) |
| `SUPERVISION_ASSIGNED` | The student | `SUPERVISION` / `studentId` | `INFO` | `assignSupervisor` by the responsable |
| `JOURNAL_VALIDATED` | The student | `JOURNAL` / `{studentId}#{week}` | `INFO` | `validateJournalEntry` |
| `JOURNAL_CHANGES_REQUESTED` | The student | `JOURNAL` / `{studentId}#{week}` | `WARNING` | `requestJournalChanges` |
| `JOURNAL_MISSING` | The intern with no entry for 2 weeks | `JOURNAL` / `{studentId}#{week}` of the missing week | `WARNING` | `reminders` (`internsByLastJournal`) |
| `NO_INTERNSHIP_DEADLINE` | The student without confirmed internship near the deadline | none | `WARNING` | `reminders` (`noInternshipByEtab`) |
| `REPORT_REVIEWED` | The student, when a decision does not complete the validation | `REPORT` / `{studentId}#{version}` | `INFO` | `reviewReport` by the company or the teacher |
| `REPORT_VALIDATED` | The student | `REPORT` / `{studentId}#{version}` | `INFO` | `reviewReport`, the decision that makes both reviewers `APPROVED` (replaces `REPORT_REVIEWED` for that decision) |

**ENT (company)**

| `type` | Who receives it | `refType` / `refId` | `level` | Producing action |
|---|---|---|---|---|
| `APPLICATION_RECEIVED` | The company of the offer | `APPLICATION` / `{offerId}#{studentId}` | `INFO` | `applyToOffer` |
| `CONVENTION_SIGNATURE_REQUIRED` | The company: at creation and resubmission (fill your fields), then when `currentActorId` is the company | `CONVENTION` / `conventionId` | `WARNING` | `confirm`, `resubmitConvention`, `signConvention` by the student |
| `CONVENTION_REJECTED` | The company, when the responsable rejects | `CONVENTION` / `conventionId` | `INFO` | `rejectConvention` by the responsable |
| `CONVENTION_MODIFIED` | The company, when the student asked for the modification | `CONVENTION` / `conventionId` | `INFO` | `requestConventionModification` by the student |
| `CONVENTION_CORRECTED` | The company | `CONVENTION` / `conventionId` | `INFO` | `correctConvention` by the responsable |
| `CONVENTION_APPROVED` | The company | `CONVENTION` / `conventionId` | `INFO` | `signConvention` by the responsable |
| `CONVENTION_BLOCKED` | The company when `currentActorId` is the company for more than 5 days | `CONVENTION` / `conventionId` | `WARNING` | `reminders` (`stuckByEtab`) |
| `JOURNAL_SUBMITTED` | The company of the student's internship | `JOURNAL` / `{studentId}#{week}` | `INFO` | `putJournalEntry`, first creation of the entry (a re-save of a `SUBMITTED` entry sends nothing) |
| `JOURNAL_RESUBMITTED` | The company that asked for changes | `JOURNAL` / `{studentId}#{week}` | `INFO` | `putJournalEntry` on a `CHANGES_REQUESTED` entry |
| `REPORT_SUBMITTED` | The company (`Reports.companyId`) | `REPORT` / `{studentId}#{version}` | `WARNING` | `report-ingest` (new version) |
| `REPORT_VALIDATED` | The company when the teacher's decision completes the validation | `REPORT` / `{studentId}#{version}` | `INFO` | `reviewReport` by the teacher |

**ENS (teacher)**

| `type` | Who receives it | `refType` / `refId` | `level` | Producing action |
|---|---|---|---|---|
| `SUPERVISION_REQUESTED` | The requested teacher | `SUPERVISION` / `studentId` | `WARNING` | `requestSupervision` |
| `SUPERVISION_ASSIGNED` | The assigned teacher | `SUPERVISION` / `studentId` | `INFO` | `assignSupervisor` by the responsable |
| `REPORT_SUBMITTED` | The teacher (`Reports.teacherId`) | `REPORT` / `{studentId}#{version}` | `WARNING` | `report-ingest` (new version) |
| `REPORT_VALIDATED` | The teacher when the company's decision completes the validation | `REPORT` / `{studentId}#{version}` | `INFO` | `reviewReport` by the company |

**RESP (responsable)**

| `type` | Who receives it | `refType` / `refId` | `level` | Producing action |
|---|---|---|---|---|
| `CONVENTION_SIGNATURE_REQUIRED` | Every `RESP` of the institution (queue `RESP#{etab}`) | `CONVENTION` / `conventionId` | `WARNING` | `signConvention` by the company (state `SIGNED_COMPANY`) |
| `CONVENTION_READY_TO_SIGN` | Every `RESP` of the institution, when an update makes `completion.complete` true while the state is `DRAFT` (the convention can be resubmitted) | `CONVENTION` / `conventionId` | `WARNING` | `updateConventionFields` |
| `CONVENTION_REJECTED` | Every `RESP` of the institution, when the company rejects | `CONVENTION` / `conventionId` | `WARNING` | `rejectConvention` by the company |
| `CONVENTION_MODIFIED` | Every `RESP` of the institution | `CONVENTION` / `conventionId` | `WARNING` | `requestConventionModification` by the student or the company |
| `CONVENTION_STUCK` | Every `RESP` of the institution | `CONVENTION` / `conventionId` | `WARNING` | `reminders` (`stuckByEtab`, more than 5 days) |

`CONVENTION_SIGNED` has no row for the company (it receives `CONVENTION_SIGNATURE_REQUIRED` when the student signs) nor for the responsable (informed when it is its turn); `CONVENTION_CORRECTED` has no row for the responsable (the author). **Convention notifications never contain field values, names or the reason of a rejection or modification**: fixed text plus `refType` / `refId`. The title and body of `CONVENTION_READY_TO_SIGN` and `CONVENTION_MODIFIED` are the same for every recipient role.

The administrator types (`ADM`) are in 4.9.1.

### 4.10 Recommendations
**Key:** PK `studentId` (S), SK `rank` (N, 1..5)

| Attribute | Type | Notes |
|---|---|---|
| `offerId` | S | |
| `score` | N | 0..100 |
| `computedAt` | S | |

Recompute = one `transact_write_items` replacing the 5 items.

**Write:** `recommender`. **Read:** `offers` (the recommendations endpoint).

### 4.11 SubjectsArchive
**Key:** PK `year` (N), SK `subjectId` (S)

| Attribute | Type | Notes |
|---|---|---|
| `title`, `description` | S | |
| `tokens` | SS | Normalized stems, used by the similarity function |
| `keywords` | SS | |

Loaded by `seed.py` (5 years). **Read:** `offers` (similarity check queries the 5 years).

### 4.12 Reference
**Key:** PK `type` (S), SK `id` (S)

| `type` | `id` | Attributes |
|---|---|---|
| `ETAB` | `{etabId}` | `name` |
| `DEPARTMENT` | `{etabId}#{deptId}` | `name` |
| `SPECIALTY` | `{deptId}#{specialtyId}` | `name`, `compatibleWith` (SS of offer domains) |
| `CONV_TEMPLATE` | `{etabId}#v{n}` | `version` (N), `structure` (M: `header`, `title`, `sections`, `articles`, `signatories`, `footer`, the shape of `ConventionTemplateInput`), `createdAt`. Immutable once written |
| `EMAIL` | lowercased email | `userId`. **Uniqueness lock + login lookup** (written at signup) |
| `COUNTER` | `{etabId}#{year}` | `seq` (N). Last `shortRef` sequence issued for that institution and year |
| `SETTINGS` | `{etabId}` | `deadline` (date), `deadlineEnabled` (BOOL), `templateVersion` (N, **the current template version**) |
| `ISSUE` (new) | `{kind}#{refId}` | `openedAt`, `notifiedAt` |

**`id` versus `code`.** The API exposes a `code` next to the `id` of departments and specialties. `code` is the last segment of the `id` and is the value stored in `Users.department` and `Users.specialty`. In `SPECIALTY`, `{deptId}` in the id is the **full department id** (`{etabId}#{deptId}`), so ids never collide between institutions: `ETAB1#INFO#IA` has `code = IA`.

| Item | `id` | `code` (sent in `department` / `specialty`) |
|---|---|---|
| `DEPARTMENT` | `ETAB1#INFO` | `INFO` |
| `SPECIALTY` | `ETAB1#INFO#IA` | `IA` |

**`ISSUE` items** track open configuration problems. `kind` is one of `INSTITUTION_WITHOUT_RESPONSABLE`, `DEPARTMENT_WITHOUT_SPECIALTY`, `CONVENTION_WAITING_NO_RESPONSABLE`; `refId` is the institution id, the department id or the convention id respectively. Example id: `INSTITUTION_WITHOUT_RESPONSABLE#ETAB1`. Attributes: `openedAt` (detection time), `notifiedAt` (set once the notification was published).

**Dedupe rule.** `config_health` puts the `ISSUE` item with `ConditionExpression attribute_not_exists(#t) AND attribute_not_exists(id)` (`type` is a reserved word). Only the call that creates the item sends the notification, then sets `notifiedAt`. If the item already exists the problem is already known: no new notification. When a later check finds the problem resolved, it **deletes** the item, so a problem that comes back creates a new item and a new notification. An item without `notifiedAt` (fan-out failed) is notified again by the next check.

**Templates.** Versions are items `{etabId}#v1`, `{etabId}#v2`, ... that are never modified or deleted. The current version is `SETTINGS.templateVersion`: read it, then `GetItem` the matching `CONV_TEMPLATE`. Never find the current version by sorting ids (`v10` sorts before `v2`). `PUT /v1/templates/convention` writes version n+1 in one transaction (section 6, **Template save**). Conventions copy the structure into `Conventions.templateSnapshot` and never read the template again.

**`shortRef` counter.** At the first approval of a convention, `conventions` runs `UpdateItem` `ADD seq 1` with `ReturnValues = UPDATED_NEW` on `COUNTER` `{etab}#{year}` (UTC year of `approvedAt`), **outside** the Approve transaction, and formats `PFE-{year}-{seq zero-padded to 4 digits}` (`PFE-2026-0001`; wider than 4 digits past 9999). A failed approval can leave a gap in the sequence; a number is never reused.

**Read:** all (`reference` reads `ETAB`, `DEPARTMENT`, `SPECIALTY` only; `admin` overview reads `ISSUE`). **Write:** `conventions` (templates, settings, `COUNTER`), `admin` (institutions, departments, specialties, `EMAIL` when creating a user), `auth` (`EMAIL` at signup), `config_health` (`ISSUE` create and delete).

## 5. Access patterns

| Need | Table / index | Lambda |
|---|---|---|
| Login | `Reference` GetItem (`EMAIL`, email) → `Users` GetItem | `auth` |
| Teachers of an institution by expertise | `Users.byEtabRole` (`etab`, `ENS`), filter on `expertise` | `supervision` |
| Student's applications | `Applications` by `studentId` | `applications` |
| Applications received for an offer | `Applications.byOffer` | `applications` |
| Apply: data to copy | `Offers` GetItem (`companyId`, `title`, `companyName`) and the student's `Users` GetItem (name, `specialty`, `skills`, `gouvernorat`, `etab`, `cvUploadedAt`) | `applications` |
| Company's application summary | `Offers.byCompany` (`companyId`, all pages), then per offer one `Applications.byOffer` Query with `Select=COUNT` and `FilterExpression #s IN (PENDING, VIEWED)`: `Count` = `toProcess`, `ScannedCount` = `total`, both summed over `LastEvaluatedKey` pages. No Scan, no counter, no `VIEWED` update | `applications` |
| Candidate CV link | `Offers` GetItem (owner check) → `Applications` GetItem (`studentId`, `offerId`) → `Users` GetItem (`cvUploadedAt`; absent = 404 `CV_NOT_FOUND`) → presigned GET (5 minutes) of the derived key `cvs/{studentId}/cv.pdf` | `applications` |
| Candidate profile | `Applications` GetItem (`studentId`, `offerId`: `companyId` = caller, `status`) → `Users` GetItem (`studentId`) → `Reference` GetItem (`ETAB`, `etab`, institution name). No Query, no Scan | `applications` |
| Student's own CV link | `Users` GetItem (caller: `cvUploadedAt`) → presigned GET (5 minutes) of `cvs/{userId}/cv.pdf` | `auth` |
| CV confirm: reads | S3 HEAD + ranged GET of the first bytes (`%PDF-`) of the fixed key, `Applications` Query by `studentId` with `FilterExpression #s IN (active statuses)` (at most 5 items) | `auth` |
| CV delete: reads | `Applications` Query by `studentId` with the same filter, then S3 `delete_object` | `auth` |
| Company's offers | `Offers.byCompany` | `offers` |
| Open offers by gouvernorat | `Offers.openByRegion` | `offers` |
| Offers filtered by work mode | Same index as above (`openByRegion`, or `byCompany` for an `ENT`) plus `FilterExpression` (`ONSITE` also matches `attribute_not_exists(workMode)`) | `offers` |
| Conventions waiting for an actor | `Conventions.pendingByActor` (student id, company id or `RESP#{etab}`; the RESP queue holds `DRAFT` and `SIGNED_COMPANY` conventions) | `conventions` |
| Company's conventions | `Conventions.byCompany` | `conventions` |
| Deadline read by a student | `Users` GetItem (`etab`) → `Reference` GetItem (`SETTINGS`, `{etab}`) | `conventions` |
| Convention audit | `ConventionEvents` by `conventionId` | `conventions` |
| Current template of an institution | `Reference` `GetItem` (`SETTINGS`, `{etab}`) → `templateVersion` → `Reference` `GetItem` (`CONV_TEMPLATE`, `{etab}#v{n}`) | `conventions`, `applications` |
| Confirm: data to read (outside the transaction) | `Applications` `GetItem` (`studentId`, `offerId`) and the student's other active `Applications` (`Query` by `studentId`), the current template (above), student `Users` `GetItem`, company `Users` `GetItem` (`companyId`), `Offers` `GetItem`, `Reference` `GetItem` for `ETAB`, `DEPARTMENT`, `SPECIALTY` (display names of the AUTO values) | `applications` |
| Read one convention (full) | `Conventions` `GetItem` (`ConsistentRead`) then the `ConventionEvents` `Query` | `conventions` |
| Fields, sign, request-modification, correct, reject, resubmit: precondition read | `Conventions` `GetItem` (`ConsistentRead`), then the transaction of section 6 | `conventions` |
| Recipients of a convention notification | Student, company ids from the item; every RESP of the institution by `Users.byEtabRole` (`etab`, `RESP`) | `conventions` (SNS payload) |
| Next `shortRef` | `Reference` `UpdateItem` (`COUNTER`, `{etab}#{year}`, `ADD seq 1`) | `conventions` |
| Convention PDF | `Conventions` `GetItem` (full) → render → S3 `final/{conventionId}.pdf` (FINAL) or `previews/{conventionId}/{documentHash}.pdf` (PREVIEW, reused while the hash is unchanged, 1-day lifecycle) → presigned GET (5 minutes) | `conventions` |
| Approved, no supervisor | `Conventions.noSupervisor` | `supervision` |
| Teacher's requests | `Supervisions.byTeacher` (`REQUESTED`) | `supervision` |
| Student's own supervision | `Supervisions` GetItem by `studentId` (the caller) | `supervision` |
| Supervision request / assign: data to copy | Student and teacher `Users` GetItem, `Conventions` GetItem (`Users.conventionId`) | `supervision` |
| Student's journals | `Journals` by `studentId` | `journals` |
| Save a journal entry | `Journals` GetItem (`studentId`, `week`) → conditional Put or UpdateItem on `#s` | `journals` |
| Request changes on a journal entry | Student `Users` GetItem → `Conventions` GetItem (company check) → `Journals` GetItem → conditional UpdateItem (`#s = SUBMITTED`) | `journals` |
| Reports to review | `Reports.pendingForCompany` / `pendingForTeacher` | `reports` |
| Versions and status of a report | `Reports` by `studentId` | `reports` |
| Latest report of each student of a company | `Reports.byCompany` (`companyId`, descending `submittedAt`, all pages), highest `version` per `studentId` kept in the Lambda | `reports` |
| Latest report of each supervised student | `Reports.byTeacher` (`teacherId`, descending `submittedAt`, all pages), highest `version` per `studentId` kept in the Lambda | `reports` |
| Report version creation | S3 `head_object` (title) + student `Users` GetItem + `Conventions` GetItem + `Supervisions` GetItem (names, titles) | `report-ingest` |
| Conventions blocked 5+ days | `Conventions.stuckByEtab` (`stepSince < now-5d`) | `reminders` |
| Interns without journal for 2 weeks | `Users.internsByLastJournal` (`lastJournal < now-14d`) | `reminders` |
| Students without internship | `Users.noInternshipByEtab` | `reminders` |
| Notifications | `Notifications` by `userId` (descending) | `notifications` |
| Mark all notifications read | `Notifications` Query by `userId` (`FilterExpression #r = :false`), then UpdateItem per unread item | `notifications` |
| Admin list, exact e-mail | `Reference` GetItem (`EMAIL`, email) → `Users` GetItem | `admin` |
| Admin list, role + institution | `Users.byEtabRole` (`etab`, `role`) | `admin` |
| Admin list, role only | `Users.byRole` (`role`), newest first | `admin` |
| Admin list, no filter | `Users.allByCreatedAt` (`gsiAll = "ALL"`), newest first | `admin` |
| Admin list, institution only | `Users.byEtabRole` (`etab`, no sort-key condition) | `admin` |
| Users created in the last 7 days | `Users.allByCreatedAt` (`createdAt >= now-7d`, `COUNT`) | `admin` |
| Count users by role | `Users.byRole`, one `COUNT` query per role | `admin` |
| Institution counts (`include=counts`) | Per institution of the page: `Reference` Query `DEPARTMENT` (`id begins_with {etab}#`, `COUNT`), `Reference` Query `SPECIALTY` (`id begins_with {etab}#`, `COUNT`), `Users.byEtabRole` (`etab`, `role = RESP` / `ENS` / `ETU`, one `COUNT` each). Follow `LastEvaluatedKey` | `admin` |
| All admins (to notify them) | `Users.byRole` (`ADM`) | `admin`, `config_health` |
| Open issues for the admin home | `Reference` Query `ISSUE`, `id begins_with {kind}#` (names by `BatchGetItem` on `ETAB` / `DEPARTMENT`) | `admin` |
| Public institutions | `Reference` Query `ETAB` | `reference` |
| Public departments of an institution | `Reference` Query `DEPARTMENT`, `id begins_with {etab}#` | `reference` |
| Public specialties of a department | `Reference` Query `SPECIALTY`, `id begins_with {departmentId}#` | `reference` |
| Check: institutions without RESP | `Reference` Query `ETAB`, then `Users.byEtabRole` (`etab`, `RESP`), `Limit 1` per institution | `config_health` |
| Check: departments without specialty | `Reference` Query `DEPARTMENT`, then Query `SPECIALTY` (`begins_with {departmentId}#`), `Limit 1` per department | `config_health` |
| Check: conventions waiting for a missing RESP | `Conventions.pendingByActor` (`RESP#{etab}`) for each institution without RESP | `config_health` |
| Issue opened / resolved | `Reference` conditional put / delete of `ISSUE` | `config_health` |
| Recommendations | `Recommendations` by `studentId` | `offers` |
| Similarity archive | `SubjectsArchive` by `year` | `offers` |
| QR verification | `Conventions` `GetItem` by `conventionId` with `ProjectionExpression` `#s`, `shortRef`, `approvedAt`, `etab`, then `Reference` `GetItem` (`ETAB`, `etab`) for the institution name | `verify` |

## 6. Transactions

| Operation | Items | Conditions |
|---|---|---|
| **Signup** | `Users` (put, with `gsiAll = "ALL"`), `Reference` (put `EMAIL`) | `attribute_not_exists` on both. Failure → 409 `EMAIL_TAKEN`. Public roles only: `ETU`, `ENT`, `ENS` (`RESP` and `ADM` are created by `admin` / seed) |
| **Admin creates a user** | `Users` (put, with `gsiAll = "ALL"`), `Reference` (put `EMAIL`) | Same transaction as **Signup**: `attribute_not_exists` on both, failure → 409 `EMAIL_TAKEN`. Any role, including `RESP` and `ADM` |
| **Admin updates a user** (single item, not a transaction) | `Users` (update of whitelisted fields only) | `attribute_exists(userId)`; caller ≠ target when `role` changes (403 `CANNOT_CHANGE_OWN_ROLE`); no check on "last RESP" (allowed, raises a notification) |
| **Open a configuration issue** (single item, not a transaction) | `Reference` (put `ISSUE`) | `attribute_not_exists` on the key; ConditionalCheckFailed means already known, no notification |
| **Apply** | `Users` (`activeCount + 1`), `Applications` (put, **with the snapshot fields** `offerTitle`, `companyName`, `studentName`, `specialty`, `skills`, `gouvernorat`, `etab`, `cvAvailable` = the student's `Users.cvUploadedAt` exists) | `activeCount < 5`; application does not exist. Failure → 409. The snapshot values are read just before (`Offers`, student `Users`), outside the transaction |
| **Leave active set** (`REJECTED`, `DECLINED`, `WITHDRAWN`) | `Applications` (status), `Users` (`activeCount - 1`) | Current status is active; `activeCount > 0` |
| **CV confirm** (up to 6 items) | `Users` (`SET cvFileName, cvSize, cvUploadedAt`, `REMOVE cvKey`), up to 5 active `Applications` (`SET cvAvailable = true`) | `Users`: `attribute_exists(userId)`. Each application: `attribute_exists(studentId) AND #s IN (PENDING, VIEWED, IN_PROGRESS, ACCEPTED)`. S3 checks (exists, PDF, at most 5 MB) happen **before**: nothing at the key → 409 `CV_NOT_UPLOADED`; invalid file → delete the object, run **CV delete**, answer 400. A cancelled transaction (an application left the active set meanwhile): re-read and retry **once**, a second failure is a 409 `INVALID_STATE` |
| **CV delete** (up to 6 items) | `Users` (`REMOVE cvFileName, cvSize, cvUploadedAt, cvKey`), up to 5 active `Applications` (`SET cvAvailable = false`) | Same conditions and retry as **CV confirm**. Then S3 `delete_object` (also when there was no CV, so an unconfirmed upload disappears too). If the delete fails after the transaction, the orphan is unreachable: every read path checks `cvUploadedAt` first |
| **Confirm** (up to 8 items) | `Applications` (`CONFIRMED`), up to 4 other active `Applications` (`WITHDRAWN`), `Users` (`activeCount = 0`, `conventionId`, remove `sansStageEtab`), `Conventions` (put: `SUBMITTED`, `studentName`, `companyName`, `offerTitle`, `templateVersion`, `templateSnapshot` of the **current** template read just before, `values` with the resolved AUTO values, `completion`, `documentHash`, `signatures = []`, `currentActorId` = the student, `stepSince`, `createdAt`), `ConventionEvents` (put `SUBMITTED`) | Application `#s = ACCEPTED`; each other application `#s IN (PENDING, VIEWED, IN_PROGRESS, ACCEPTED)`; `Users.activeCount = :n` (`:n` = the count read just before, so a concurrent apply or leave makes it fail) and `attribute_not_exists(conventionId)`; `attribute_not_exists(conventionId)` on the new `Conventions` item and the event. On failure: re-read everything and retry **once**; a second failure is a 409, and if the application is already `CONFIRMED` the retry answers 409 `INVALID_STATE`. No template for the institution: 409 `TEMPLATE_NOT_FOUND` before the transaction |
| **Sign** (2 items; 4 for the RESP, see Approve) | `Conventions` (`state`, append to `signatures`, `currentActorId`, `stepSince`; first signature also `frozenHash = documentHash`, `frozenAt`), `ConventionEvents` (put `SIGNED`) | `#s = :expected` (SUBMITTED for ETU, SIGNED_STUDENT for ENT, SIGNED_COMPANY for RESP); `currentActorId = :caller`; `documentHash = :h` where `:h` is the hash recomputed from the item just read; first signature `attribute_not_exists(frozenHash)`, later ones `frozenHash = :h` (else 409 `DOCUMENT_CHANGED`); `completion.complete = :true`. Pre-checks in the Lambda give 409 `NOT_YOUR_TURN`, `DOCUMENT_INCOMPLETE` (with `details.missing`), `INVALID_STATE` |
| **Reject convention** (2 items) | `Conventions` (`DRAFT`, `rejectionReason`, `signatures = []`, remove `frozenHash` and `frozenAt`, `currentActorId = RESP#{etab}`, `stepSince`), `ConventionEvents` (put `REJECTED` with `reason`) | `#s IN (SUBMITTED, SIGNED_STUDENT, SIGNED_COMPANY)`. Failure → 409 `INVALID_STATE` |
| **Approve** (4 items, the RESP signature) | `Conventions` (`APPROVED`, append the RESP signature, `approvedAt`, `finalPdfKey`, `finalSha256`, `shortRef = if_not_exists`, remove `currentActorId` / `stepSince`, `noSupervisorEtab` unless the student has an `ASSIGNED` supervision read just before), `Users` (student: `stageEtab`, `lastJournal = if_not_exists(lastJournal, :now)`), `ConventionEvents` (put `SIGNED`, put `APPROVED`) | `#s = SIGNED_COMPANY`; `currentActorId = RESP#{etab}`; `frozenHash = :h AND documentHash = :h`. The final PDF is rendered and uploaded **before** the transaction (the key is deterministic, an orphan is overwritten by the next try); `shortRef` comes from the counter (4.12) |
| **Template save** (2 items) | `Reference` (put `CONV_TEMPLATE` `{etab}#v{n+1}`), `Reference` (update `SETTINGS`: `templateVersion = n+1`) | `attribute_not_exists` on the new version; `templateVersion = :n` on `SETTINGS` (first template: `attribute_not_exists(templateVersion)`). Failure (two RESP saving at once) → 409 |
| **Fields** (2 items) | `Conventions` (`SET values.#k` per changed key, `REMOVE` for an emptied key, `completion`, `documentHash`), `ConventionEvents` (put `FIELDS_UPDATED`, `fieldCount`) | `attribute_not_exists(frozenHash)`; `#s IN (SUBMITTED, DRAFT)`; `documentHash = :old` (the hash read; the student and the company write disjoint keys but share the hash, so a lost race is retried up to 3 times with a fresh read). Frozen at the time of the read or at a retry → 409 `DOCUMENT_FROZEN`. A write that changes nothing writes nothing |
| **Request modification** (2 items) | `Conventions` (`DRAFT`, `signatures = []`, remove `frozenHash`, `frozenAt`; `currentActorId = RESP#{etab}`, `stepSince`; from `APPROVED` also remove `approvedAt`, `finalPdfKey`, `finalSha256`, `noSupervisorEtab`), `ConventionEvents` (put `MODIFIED`, `oldHash`, optional `reason`) | `attribute_exists(frozenHash)`; `#s IN (SIGNED_STUDENT, SIGNED_COMPANY, APPROVED)`. Failure → 409 `INVALID_STATE`. `Users.stageEtab` and the journals are not touched |
| **Correct** (2 items) | `Conventions` (`templateSnapshot` rewritten with the corrected STATIC values and articles, `documentHash`), `ConventionEvents` (put `CORRECTED`, `oldHash`, `newHash`) | `#s = DRAFT`; `documentHash = :old`. Failure → 409 `INVALID_STATE` (or retry on a hash race) |
| **Resubmit** (2 items) | `Conventions` (`SUBMITTED`, `currentActorId` = student id, `stepSince`), `ConventionEvents` (put `RESUBMITTED`) | `#s = DRAFT`; `completion.complete = :true` (else 409 `DOCUMENT_INCOMPLETE` with `details.missing`). Failure → 409 `INVALID_STATE` |
| **Report decision** | `Reports` (decision, remove `pending*`, maybe `status`), audit event | Version is the latest; this reviewer's decision still pending |
| **Supervision response / assign** | `Supervisions` (status), `Conventions` (remove `noSupervisorEtab`) | Status is `REQUESTED` (or no record, for `assign`) |
| **Supervision request** (single item) | `Supervisions` (put, **with `studentName`, `specialty`, `teacherName`, `subjectTitle`, `companyName`**) | No record, or the current record is `DECLINED`; convention `APPROVED` |
| **Journal first save** (single item) | `Journals` (put: `state = SUBMITTED`, `validated = false`, `changeHistory = []`) | `attribute_not_exists(studentId)` |
| **Journal request changes** (single item) | `Journals` (`state = CHANGES_REQUESTED`, `changeRequest = {comment, requestedAt}`) | `#s = SUBMITTED`. Failure → 409 `JOURNAL_NOT_SUBMITTED` |
| **Journal resubmission** (single item) | `Journals` (`state = SUBMITTED`, `content`, `submittedAt`, `changeHistory` + `{comment, requestedAt, resolvedAt}`, remove `changeRequest`), `Users.lastJournal` as today | `#s = CHANGES_REQUESTED AND changeRequest.requestedAt = :ra`. Failure → 409 |
| **Journal validate** (single item) | `Journals` (`state = VALIDATED`, `validated = true`, `validatedBy`, `validatedAt`, `comment`) | `#s = SUBMITTED`. Failure → 409 `JOURNAL_NOT_SUBMITTED` |
| **Report version created** (S3 event, single item) | `Reports` (put, **with `title`, `studentName`, `companyName`, `teacherName`, `offerTitle`**, `pendingCompanyId`, `pendingTeacherId`) | `attribute_not_exists(version)` on the new version number |
| **Mark all notifications read** (not a transaction) | `Notifications` (one `UpdateItem` per unread item) | `#r = :false` per item |

Keep `Confirm` under the 100-item limit: the 5-application cap is what bounds it, so enforce the cap in **Apply** and never raise it without rechecking.

## 7. Decisions (closed)

1. **Responsable queue key:** `RESP#{etab}`, one queue per institution, so any responsable of that institution can sign.
2. **Offers visibility:** offers are visible to every institution. `openByRegion` is keyed on `status` only; offers carry no `etab`.
3. **Supervision history:** none. One record per student, a declined request is overwritten by the next one.
4. **Signup exists:** `POST /v1/auth/signup` (public, roles `ETU`, `ENT`, `ENS`). Email uniqueness uses the `EMAIL` item in `Reference`; login reads that item instead of a GSI (strongly consistent, so signup then login always works). **The cahier needs this endpoint added to section 9.**

## 8. Error codes used by the admin, reference, contract v1.1 and structured convention features

All errors use `{ error: { code, message, details, requestId } }`.

| HTTP | `code` | Where | Notes |
|---|---|---|---|
| 400 | `VALIDATION_ERROR` | all new operations | Unknown field, malformed `email`, bad cursor, missing `etab` (`/reference/departments`) or `department` (`/reference/specialties`), `etab` sent for an ADM |
| 401 | `UNAUTHORIZED` | all `admin` operations | Code name to align with `common/errors.py` (the spec only shows the HTTP status) |
| 403 | `FORBIDDEN` | all `admin` operations | Caller is not an ADM. Code name to align, as above |
| 403 | `CANNOT_CHANGE_OWN_ROLE` | `PATCH /v1/admin/users/{id}` | New |
| 404 | `NOT_FOUND` | `PATCH /v1/admin/users/{id}` | Code name to align, as above |
| 409 | `EMAIL_TAKEN` | `POST /v1/admin/users` (and signup) | Transaction condition failed on `Users` or `Reference` `EMAIL` |
| 429 | `RATE_LIMITED` | `/v1/reference/*` | Code name to align, as above |
| 400 | `VALIDATION_ERROR` | `request-changes`, `createReportUploadUrl`, `listPendingReports`, `listOffers`, `adminListInstitutions` | `comment` missing or not 1 to 1000 characters; `title` not 1 to 200 characters (or encoded over 1500 bytes); `scope` not `pending` or `all`, or `pending=me` together with `scope=all`; `workMode` not in the enum; `include` not `counts`; unknown field in a body |
| 403 | `FORBIDDEN` | `getApplicationCvUrl`, `requestJournalChanges`, `getApplicationSummary` | Caller is not an ENT, or does not own the offer / the student's internship |
| 404 | `NOT_FOUND` | `getApplicationCvUrl` | `details.reason` = `OFFER_NOT_FOUND` or `APPLICATION_NOT_FOUND`. The missing-CV case is now its own code, `CV_NOT_FOUND` below |
| 404 | `NOT_FOUND` | `requestJournalChanges`, `validateJournalEntry` | The journal entry does not exist |
| 409 | `JOURNAL_NOT_SUBMITTED` | `requestJournalChanges`, `validateJournalEntry` | The entry is `VALIDATED` or `CHANGES_REQUESTED`. Condition on `#s` failed. New |
| 409 | `JOURNAL_VALIDATED` | `putJournalEntry` | The entry is `VALIDATED`, final. New |
| 400 | `VALIDATION_ERROR` | `updateConventionFields`, `putConventionTemplate`, `correctConvention` | `details.fields` is an **object** `{ key: message }` here (an array elsewhere). Fields: value invalid for its type or too long, unknown key, `values` over 100 KB. Template: duplicate keys, empty label, STATIC without value, AUTO without a valid binding, value on a non-STATIC or binding on a non-AUTO field, no STUDENT field or no COMPANY field, article without a title, duplicate section or article ids, signatories not exactly `ETU`, `ENT`, `RESP`, template over 100 KB or 80 fields. Lone UTF-16 surrogates are refused |
| 403 | `FIELD_NOT_ALLOWED` | `updateConventionFields`, `correctConvention` | A student writing a non-STUDENT key, a company writing a non-COMPANY key, the RESP writing a non-STATIC key. `details.keys` lists them. New |
| 409 | `DOCUMENT_FROZEN` | `updateConventionFields` | `frozenHash` is set or the state is not `SUBMITTED` / `DRAFT`. Use `request-modification`. New |
| 409 | `DOCUMENT_INCOMPLETE` | `signConvention`, `resubmitConvention` | `completion.complete` is false. `details.missing` = labels of the missing required fields (labels only, never values). New |
| 409 | `DOCUMENT_CHANGED` | `signConvention` | The recomputed `documentHash` differs from `frozenHash`. New |
| 409 | `NOT_YOUR_TURN` | `signConvention` | The caller is a party of the convention but not `currentActorId`. Replaces the 403 "wrong signature step" of contract-v1. New |
| 409 | `INVALID_STATE` | `signConvention`, `rejectConvention`, `requestConventionModification`, `correctConvention`, `resubmitConvention`, `updateApplicationStatus` | The state does not allow the operation, or a retry found the transition already done. `details.state` = current state. **Code name to align with `common/errors.py`** |
| 409 | `TEMPLATE_NOT_FOUND` | `updateApplicationStatus` (`confirm`) | The institution has no current template. New |
| 400 | `VALIDATION_ERROR` | `updateMe` | Field outside the caller's role whitelist, unknown field, `bio` over 500, link not https, over 200, wrong host for `linkedin` / `github`, credentials in the URL, `javascript:` or `data:` scheme. `details.fields` is an **array** of field names |
| 400 | `VALIDATION_ERROR` | `confirmCv` | `fileName` missing, not 1 to 150 characters, empty once sanitized (`details.fields`); or the object is not a PDF or is over 5 MB (`details.reason` = `NOT_A_PDF` / `FILE_TOO_LARGE`) |
| 409 | `CV_NOT_UPLOADED` | `confirmCv` | Nothing exists at the student's fixed key. New |
| 404 | `CV_NOT_FOUND` | `getMyCvUrl`, `getApplicationCvUrl` | The student has no CV (`cvUploadedAt` absent). On `getApplicationCvUrl`, `details.reason` = `CV_NOT_FOUND` is kept. New (replaces `NOT_FOUND` + reason) |
| 409 | `INVALID_STATE` | `confirmCv`, `deleteMyCv` | An application left the active set during the transaction twice in a row. Retry |
| 403 | `FORBIDDEN` | `getCandidateProfile` | The application belongs to another company |
| 403 | `PROFILE_ACCESS_ENDED` | `getCandidateProfile` | Application is `REJECTED`, `DECLINED` or `WITHDRAWN`. `details.status` = the status. New |
| 404 | `NOT_FOUND` | `getCandidateProfile` | `details.reason` = `APPLICATION_NOT_FOUND` (no `Applications` item) or `STUDENT_NOT_FOUND` (no `Users` item) |
| 401 / 403 | `UNAUTHORIZED` / `FORBIDDEN` | `confirmCv`, `getMyCvUrl`, `deleteMyCv`, `createCvUploadUrl` | Not an ETU |

## 9. Points to confirm

1. **Notification types:** the spec lists none (`type` was a free string). The 14 user-facing values in `NotificationType` are derived from the flows; replace them with the real list of `notifier`.
2. **`SPECIALTY` id:** written as `{deptId}#{specialtyId}`. This section reads `{deptId}` as the full department id (`ETAB1#INFO#IA`). If the seed uses the short code, two institutions with the same department and specialty codes would collide.
3. **Codes:** `department` code = last segment of the `DEPARTMENT` id, `specialty` code = last segment of the `SPECIALTY` id, and these are what `Users.department` / `Users.specialty` store. How a code is chosen when an admin creates a department or specialty (`DepartmentInput` and `SpecialtyInput` have only `name`) is not specified.
4. **`etab` by role:** required for ETU, ENS, RESP; omitted for ENT and ADM; promoting a user to ADM removes `etab`.
5. **Admin list:** `etab` alone is allowed (`byEtabRole` on the partition key only).
6. **Department issue:** no `DEPARTMENT` value exists in `NotificationRefType`, so `DEPARTMENT_WITHOUT_SPECIALTY` uses `INSTITUTION` with the department id as `refId`. Adding a `DEPARTMENT` ref type would be cleaner.
7. **Overview freshness:** the three lists come from `ISSUE` items, so they reflect the last check; `since` is `openedAt` (detection time), not the convention's `stepSince`.
8. **Producers of admin notifications** publish to SNS with explicit recipient ids and `notifier` stays the only writer of `Notifications`.
9. **Own role:** the 403 applies only when the requested role differs from the current one; sending the same role is accepted as a no-op.
10. **Unknown filter values** on the public reference lists return `200` with an empty list, not 404.
11. **Role changes** do not clean up related data (a former student's applications, a former RESP's pending queue).
12. **Contract change after `contract-v1`:** the header says changes need approval from all three members. This whole change set needs it.
13. **Snapshots are never refreshed**, except `cvAvailable`. `companyName` (offers), the Application, Supervision, Convention and Report names and titles keep the value of the creation day. `cvAvailable` is the exception: CV confirm and delete update it on the student's **active** applications; the others keep their last value, and `cv-url` reads the profile live.
14. **Name format:** `studentName` and `teacherName` are `{firstName} {lastName}`; `etab` in `Application` is the institution id (the UI resolves the name with `/v1/reference/institutions`); `specialty` is the short code, as in `Users`. `subjectTitle` is the title of the student's offer.
15. **`workMode`:** `PATCH` may change it at any time; the filter applies to the `ENT` own-offers list too; a filtered page can hold fewer than `limit` items.
16. **Summary:** includes every offer of the caller whatever its status, including offers with 0 applications; `toProcess` of a `CLOSED` or `FILLED` offer still counts its `PENDING` and `VIEWED` applications. `total` counts all statuses.
17. **CV access (company):** `getApplicationCvUrl` keeps its rule: any existing application gives access, whatever its status (including `WITHDRAWN`, `DECLINED`, `REJECTED`). It now serves the student's current CV and answers 404 `CV_NOT_FOUND` when there is none. A non-owner always gets 403. See item 38 for the difference with the candidate profile.
18. **Deadline for ETU:** when the institution has no `SETTINGS` item, `GET /v1/settings/deadline` answers `deadlineEnabled = false`, `deadline = null` for both roles.
19. **Journal:** `JOURNAL_SUBMITTED` goes to the company only (not the teacher) and only on the first creation of an entry; `validate` on an already validated entry used to be accepted, it is now a 409; the history keeps the company's comments as written.
20. **Reports `scope=all`:** the latest version is the highest `version`; the cursor is an offset into the recomputed list (it can shift if a new version arrives between two pages); `pending=me` stays accepted as a legacy synonym; the `operationId` `listPendingReports` is kept although the operation now also lists `all`.
21. **Report `title`:** optional, absent when not given (no default title); sent through `x-amz-meta-title` percent-encoded, limited to 1500 encoded bytes.
22. **Notifications:** the `level` rule (`WARNING` when the recipient must act), the recipients of the convention and reminder types, `REPORT_VALIDATED` to the other reviewer and the student, `REPORT_REVIEWED` not sent on the decision that validates, no notification on student-driven application changes (`confirm`, `decline`, `withdraw`), and bodies free of names and titles (strictest reading of "user-written content") are all assumptions to confirm with the `notifier` owner. `refId` of `APPLICATION` is `{offerId}#{studentId}`.
23. **`read-all`** has no cap on the number of notifications; the 90-day TTL bounds it. A Lambda timeout would leave some unread (a second call finishes the job).
24. **Institution counts** are computed per page (5 `COUNT` queries per institution, `COUNT` queries read the items, so cost is the size of the `Users` partitions); `SPECIALTY` ids are read as `{etabId}#{deptId}#{specialtyId}` (point 2), which is what makes `begins_with {etab}#` correct. If the seed uses short department codes in specialty ids, the `specialties` count is wrong.
25. **Convention notifications.** `CONVENTION_SIGNATURE_REQUIRED` now also reaches the company at creation and resubmission (it must fill its fields in parallel). `CONVENTION_READY_TO_SIGN` = the form became complete through the other party's update: sent to the student in `SUBMITTED`, to the RESP in `DRAFT`. `CONVENTION_SIGNED` only goes to the student when the company signs. `CONVENTION_BLOCKED` goes to the student or company that holds `currentActorId` after 5 days, `CONVENTION_STUCK` stays the RESP reminder. The RESP is also notified of a company rejection (missing before). All to confirm with the `notifier` owner.
26. **`DRAFT` is owned by the RESP.** `reject` and `request-modification` set `currentActorId = RESP#{etab}`, so `DRAFT` conventions appear in the RESP queue (`pendingByActor`) and in `stuckByEtab`. The student and the company can still edit their fields in `DRAFT`; only the RESP can resubmit.
27. **AUTO values are display values, resolved once.** `student.department`, `student.specialty` and `institution.name` are resolved to the **names** (not the short codes) from `Reference` at confirmation; `offer.workMode` is the enum code; `company.contactName` is `{firstName} {lastName}` of the company user; `company.email` and `student.email` are the `Users` e-mails. They are never refreshed (same rule as the other snapshots, point 13).
28. **Reopening an `APPROVED` convention** removes `approvedAt`, the final PDF fields and `noSupervisorEtab`; `shortRef`, `Users.stageEtab`, journals, reports and supervision are untouched. The public verification of the old QR code answers `verified = false` until the next approval, which keeps the same `shortRef`.
29. **Canonical hash details** beyond the brief: line endings are normalized to `\n`, the trim character set is explicit, stored values are already trimmed and NFC, lone surrogates are refused (section 11).
30. **Limits** chosen here: value 2000 characters (`PUT /fields`), static value 5000, article text 20000, template 100 KB and 80 fields, `values` 100 KB. Template validation also refuses duplicate section or article ids and signatories other than `ETU`, `ENT`, `RESP`.
31. **PDF.** Rendered by `conventions` with a Lambda layer (section 10), Latin text only. Arabic names or text would need an Arabic font plus shaping libraries.
32. **The `logoKey`** is an existing S3 key (uploaded by the seed or by hand); no upload endpoint is defined in this change.
33. **Confirm runs in `applications`** (the route owner), through `common/convention_doc.py`; 4.4 of contract-v1 said `conventions`.
34. **Bucket:** CVs go in the existing private documents bucket (the one holding `final/`, `previews/` and logos) under `cvs/`; the contract names no bucket, so this is an assumption. The notification of `report-ingest` must be filtered on the reports prefix, otherwise a CV upload would create a report version (section 12.1).
35. **Unconfirmed upload window:** the key is fixed, so an upload overwrites the current CV **before** `confirm` validates it. Until `confirm`, the company can download the new bytes under the old metadata. The presigned policy enforces PDF content type and 5 MB; the PDF signature check happens at `confirm` only. Alternative if this is not acceptable: upload to `cvs/{userId}/pending.pdf` and copy to `cv.pdf` at `confirm` (departs from the "ONE key" wording).
36. **Invalid file at confirm** is a 400 `VALIDATION_ERROR` (`details.reason`), not a new code. The invalid object is deleted and the CV cleared, because it overwrote the previous file. `DELETE /v1/me/cv` always answers 204. `cvUploadedAt` is the S3 last-modified time.
37. **`cvKey` is dropped** (not returned, not written). Existing CVs are not migrated: students upload again. Existing objects at old keys are orphans.
38. **Rejected applicant:** `getCandidateProfile` ends with `REJECTED`, `DECLINED`, `WITHDRAWN`, but `getApplicationCvUrl` still serves the CV in those statuses (item 17). Recommended: apply `PROFILE_ACCESS_ENDED` to `cv-url` too (a change of an existing rule, so it needs the team's approval).
39. **Candidate profile reads:** ownership uses `Applications.companyId` (no `Offers` read). A missing application is 404 even if the caller is a company; another company's application is 403. `institutionName` needs a third `GetItem` (`Reference` `ETAB`), so the access path is two `GetItem` plus one; `department` and `specialty` stay short codes (the UI resolves names through `/v1/reference/*`).
40. **`updateMe` whitelist:** fields outside the role's whitelist are a 400 (the earlier text said "student fields or company fields"); `links` merge key by key; `bio` and links are returned as `""` and `{}` when empty; scheme and host are lowercased by the server before validation.
41. **CV file content** is not filtered: a CV usually contains the student's e-mail and phone. The guarantee "no e-mail, no phone" covers the API fields, not the PDF.
42. **Convention vs privacy:** a company that co-signs a convention reads its `values` (student e-mail and phone if the template has those fields; CIN, passport, birth data), as the existing contract says. "Companies never see e-mail or phone" is true for applications and the candidate profile only (section 12.3).
43. **`cvAvailable` race:** an Apply running at the same moment as a confirm or delete can copy the old value; the UI must treat `cv-url` as the authority.
44. **No admin access to CV files** (no endpoint); an admin sees `cv` metadata, `bio`, `links` through `adminListUsers`.

## 10. Deployment of this change

The new `byCompany` and `byTeacher` indexes on `Reports` mean that **the existing tables need a teardown, a deploy and a seed** (as for the admin indexes: items written before the change have no snapshot fields and DynamoDB indexes are cheapest to create empty). Existing data is not migrated.

**The seed must set the new fields** (otherwise the screens show blanks):

| Table | Attributes the seed must write |
|---|---|
| `Offers` | `companyName` (same as the company user), `workMode` (a mix of `ONSITE`, `HYBRID`, `REMOTE`) |
| `Applications` | `offerTitle`, `companyName`, `studentName`, `specialty`, `skills`, `gouvernorat`, `etab`, `cvAvailable` (true exactly when the seeded student has a CV, i.e. `cvUploadedAt`, see section 12.4) |
| `Conventions` | `studentName`, `companyName`, `offerTitle` |
| `Supervisions` | `studentName`, `specialty`, `teacherName`, `subjectTitle`, `companyName` |
| `Reports` | `title`, `studentName`, `companyName`, `teacherName`, `offerTitle`, and **`companyId` and `teacherId` on every version** (they feed the new indexes) |
| `Journals` | `state` consistent with `validated`, `changeHistory = []`, and at least one `CHANGES_REQUESTED` entry with its `changeRequest` and one entry with a non-empty `changeHistory` for demos |
| `Notifications` | A few of the new types per role, with fixed bodies (no user-written content) |

**Convention form change (structured template).** Teardown, deploy and seed again: the four `Conventions` indexes change their projection (`INCLUDE`), and existing items have no `templateSnapshot`, `values`, `completion` or `documentHash` (existing data is not migrated). The seed must also write:

| Table | What the seed must write |
|---|---|
| `Reference` | One `CONV_TEMPLATE` `{etab}#v1` per seeded `ETAB` with the template of appendix A, and `SETTINGS.templateVersion = 1` (create the `SETTINGS` item if the institution has none; keep `deadline` and `deadlineEnabled`) |
| `Conventions` | For every seeded convention: `templateVersion`, `templateSnapshot` (copy of the seeded template, with `etab`, `version`, `createdAt`), `values`, `completion`, `documentHash` (computed with the section 11 algorithm, **not** hand-typed), `signatures` (consistent with `state`: none for `SUBMITTED`, ETU for `SIGNED_STUDENT`, ETU + ENT for `SIGNED_COMPANY`, all three for `APPROVED`), `frozenHash` and `frozenAt` for every state past `SUBMITTED`, `shortRef` and `finalSha256` for `APPROVED`. Remove `renderedText`, `pdfKey`, `pdfSha256`. Keep at least one convention per state for demos, one `DRAFT` and one with a sensitive field filled |
| `ConventionEvents` | Events consistent with the state, with millisecond timestamps; no field values |
| `Notifications` | Optionally a few of the new types |
| `Reference` `COUNTER` | `{etab}#{year}` with `seq` = number of seeded `APPROVED` conventions |

**Deploy steps.** (1) Build the PDF layer (`reportlab`, `qrcode`, `Pillow`, one Unicode TTF font) for the Lambda runtime and architecture (`pip install --platform manylinux2014_x86_64 --only-binary=:all: --target python/`), attach it to `conventions` only (about 30 MB unzipped). (2) `conventions`: 512 MB, 15 s. (3) S3: lifecycle rule that expires `previews/` after 1 day; the bucket keeps `final/` and logos. (4) Add the `Conventions` read of `applications` and the `Reference` read/write of `conventions` to the Lambda role (Learner Lab: the existing LabRole already covers it).

## 11. Canonical serialization of `documentHash`

`documentHash` is what the signatures are bound to. A Python backend and a JavaScript frontend must produce the same 64 hex characters for the same document. The rules below are exhaustive.

### 11.1 Input

The hashed object has exactly these keys, built from the convention's `templateSnapshot` and `values`:

```
{
  templateVersion,                       // integer, the only non-string value
  header:  { lines: [string], logoKey },
  title,
  sections: [{ id, title, fields: [{ key, label, type, source, value }] }],
  articles: [{ id, title, text }],
  signatories: [{ role, label, hint }],
  footer: { code, revision, edition }
}
```

- `value` is the **resolved** value of the field: the snapshot `value` for `STATIC`; `values[key]` for `AUTO`, `STUDENT` and `COMPANY`.
- A missing string (a key absent from `values`, no `logoKey`, no `hint`, absent optional text) is the empty string `""`. A key is never omitted from the hashed object.
- Everything else is excluded: `binding`, `required`, `sensitive`, `placeholder`, `helpText`, the snapshot's `etab`, `version` and `createdAt`, and everything outside the document (state, signatures, ids).
- Array order is preserved (sections, fields, articles, signatories, `header.lines`).

### 11.2 String normalization (every string, keys excluded)

1. Unicode NFC.
2. `\r\n` and lone `\r` become `\n`.
3. Trim: remove leading and trailing characters of this exact set only: U+0009 to U+000D, U+0020, U+00A0, U+1680, U+2000 to U+200A, U+2028, U+2029, U+202F, U+205F, U+3000, U+FEFF. (Python `str.strip()` and JavaScript `trim()` differ on other characters such as U+0085 and U+001C to U+001F, so neither is used as is.)

Strings that contain a lone UTF-16 surrogate are refused at validation (400), so serialization never meets one.

### 11.3 Serialization

- JSON, **no whitespace** (separators `,` and `:`), object keys sorted by Unicode code point at every level (all keys are fixed ASCII names, so sorting by UTF-16 code unit gives the same order).
- Non-ASCII characters are written **raw** (not as `\uXXXX`). Escaped characters are only `"` (`\"`), `\` (`\\`), and the controls U+0000 to U+001F as `\b` `\t` `\n` `\f` `\r` or `\u00xx` with **lowercase** hex. `/` and U+007F are not escaped. (Python `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":"))` and JavaScript `JSON.stringify` on key-sorted objects both do exactly this.)
- `templateVersion` is a bare integer (`1`, not `"1"`, not `1.0`).
- Hash = SHA-256 of the **UTF-8 bytes** of that string, written as 64 **lowercase** hex characters.

### 11.4 Reference code

Python (`common/convention_doc.py`):

```python
import json, re, unicodedata, hashlib
WS = "\t\n\u000b\u000c\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
def norm(s):
    s = unicodedata.normalize("NFC", "" if s is None else s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return s.strip(WS)
def canon(x):
    if isinstance(x, str): return norm(x)
    if isinstance(x, list): return [canon(i) for i in x]
    if isinstance(x, dict): return {k: canon(v) for k, v in x.items()}
    return x
def document_hash(doc):
    s = json.dumps(canon(doc), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return s, hashlib.sha256(s.encode("utf-8")).hexdigest()
```

JavaScript (Node 18+ or browser with `crypto.subtle`; the sync `crypto` module shown is Node's):

```javascript
const crypto = require("crypto");
const WS = /^[\t-\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+|[\t-\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+$/g;
const norm = (s) => (s == null ? "" : s).normalize("NFC").replace(/\r\n?/g, "\n").replace(WS, "");
function canon(x) {
  if (typeof x === "string") return norm(x);
  if (Array.isArray(x)) return x.map(canon);
  if (x && typeof x === "object") {
    const o = {};
    for (const k of Object.keys(x).sort()) o[k] = canon(x[k]);
    return o;
  }
  return x;
}
```

### 11.5 Worked example (test vector)

Input (JSON with `\u` escapes so that the traps are visible: a trailing and leading space in `etab_name`, `e` + U+0301 in `student_name`, a CRLF in the article, the empty `logoKey`):

```json
{
  "templateVersion": 1,
  "header": {
    "lines": [
      "Universit\u00e9 de D\u00e9mo"
    ],
    "logoKey": ""
  },
  "title": "Convention de stage",
  "sections": [
    {
      "id": "s1",
      "title": "Stagiaire",
      "fields": [
        {
          "key": "etab_name",
          "label": "\u00c9tablissement",
          "type": "text",
          "source": "STATIC",
          "value": "  Universit\u00e9 de D\u00e9mo "
        },
        {
          "key": "student_name",
          "label": "Nom",
          "type": "text",
          "source": "AUTO",
          "value": "Cafe\u0301 Ben Ali"
        },
        {
          "key": "student_cin",
          "label": "CIN",
          "type": "text",
          "source": "STUDENT",
          "value": ""
        }
      ]
    }
  ],
  "articles": [
    {
      "id": "a1",
      "title": "Article 1",
      "text": "Texte \u00e0 ins\u00e9rer.\r\nLigne 2"
    }
  ],
  "signatories": [
    {
      "role": "ETU",
      "label": "L'\u00e9l\u00e8ve",
      "hint": "Signature"
    }
  ],
  "footer": {
    "code": "F-01",
    "revision": "A",
    "edition": "2026"
  }
}
```

Canonical string (what is hashed, 1 line, shown raw):

```
{"articles":[{"id":"a1","text":"Texte à insérer.\nLigne 2","title":"Article 1"}],"footer":{"code":"F-01","edition":"2026","revision":"A"},"header":{"lines":["Université de Démo"],"logoKey":""},"sections":[{"fields":[{"key":"etab_name","label":"Établissement","source":"STATIC","type":"text","value":"Université de Démo"},{"key":"student_name","label":"Nom","source":"AUTO","type":"text","value":"Café Ben Ali"},{"key":"student_cin","label":"CIN","source":"STUDENT","type":"text","value":""}],"id":"s1","title":"Stagiaire"}],"signatories":[{"hint":"Signature","label":"L'élève","role":"ETU"}],"templateVersion":1,"title":"Convention de stage"}
```

Expected `documentHash`:

```
112fae1eaa0d85b1f898008f168ecc1e60b0f9dbb06e95fc1784958721d1f9c6
```

Computed with Python 3.12.3 (`hashlib.sha256` over `json.dumps` output encoded as UTF-8) and **checked with Node v22 (`crypto.createHash('sha256')` with the JavaScript code above) and with GNU `sha256sum` on the exact canonical string**: all three give the same value. The Python and JavaScript backends and the frontend mock store must reproduce it in their unit tests.

### 11.6 What the hash does and does not prove

It binds the signatures to the visible content of the form (including the template version, the articles and the resolved values). It does not contain the convention id, the people's ids or the signatures themselves; those are bound by the `signatures` list and the audit trail.

### 11.7 `shortRef`

`PFE-{year}-{sequence}`: `year` is the UTC year of `approvedAt`, `sequence` is the per-institution, per-year counter (4.12) zero-padded to at least 4 digits (`PFE-2026-0001`). Assigned once, at the first approval.

## 12. Profile extras, student CV and candidate profile

### 12.1 CV storage

| Item | Value |
|---|---|
| Bucket | The **existing documents bucket** (already holds `final/{conventionId}.pdf`, `previews/` and the logos), new prefix `cvs/`. Reason: Learner Lab, no new infrastructure, access controlled by prefix and presigned URLs; the `previews/` lifecycle rule does not touch `cvs/` |
| Key | `cvs/{userId}/cv.pdf`, built by the Lambda from the JWT user id (or the path `studentId` for the company route). Never taken from a request body |
| Upload | Presigned POST, conditions: exact `key`, `Content-Type = application/pdf`, `content-length-range` 1 to 5242880, expires in 300 s |
| Download | Presigned GET, 300 s, `ResponseContentType = application/pdf`, `ResponseContentDisposition = inline` (in-app viewing) |
| Private | Block Public Access on, no public policy or ACL, no website hosting, default encryption, **versioning off** (otherwise delete leaves old versions). Nobody reads a CV except through a presigned URL issued by `auth` (the owner) or `applications` (the offer's company) |
| Existence | `Users.cvUploadedAt` decides; an object without it is not a CV |
| S3 event | `report-ingest` must be triggered by the reports prefix only; `cvs/` must not trigger it |

### 12.2 Candidate profile

Built from an explicit allow-list of attributes, never by filtering a copy of the `Users` item.

| Response field | Source |
|---|---|
| `studentId`, `application.status`, `application.createdAt` | `Applications` item |
| `firstName`, `lastName`, `etab`, `department`, `specialty`, `gouvernorat`, `skills` (`[]` if none), `bio` (`""`), `links` (`{}`) | `Users` item, live |
| `institutionName` | `Reference` `ETAB` |
| `cv` = `{ fileName, size, uploadedAt }` or `null` | `Users.cvFileName`, `cvSize`, `cvUploadedAt` |

Never read into the response: `email`, `passwordHash`, `createdAt`, `cvKey`, `activeCount`, `conventionId`, any attribute of `Conventions`.

| Application status | Result |
|---|---|
| `PENDING`, `VIEWED`, `IN_PROGRESS`, `ACCEPTED`, `CONFIRMED` | 200 |
| `REJECTED`, `DECLINED`, `WITHDRAWN` | 403 `PROFILE_ACCESS_ENDED` |

No side effect: no `viewedAt`, no status change, no write of any kind.

### 12.3 Données visibles par rôle (données d'un étudiant)

| Donnée | Entreprise | Enseignant | Responsable | Admin |
|---|---|---|---|---|
| Nom, prénom | Oui (liste des candidatures, profil candidat) | Oui (snapshot de la supervision, ses étudiants) | Oui (conventions de son établissement) | Oui (`adminListUsers`) |
| E-mail | **Non** via candidatures et profil candidat. Oui seulement dans la convention qu'elle cosigne, si le modèle contient le champ | Non | Seulement dans les `values` d'une convention de son établissement | Oui (`adminListUsers`) |
| Téléphone | **Non** via candidatures et profil candidat. Seulement comme champ de la convention cosignée | Non | Seulement dans les `values` d'une convention de son établissement | Non (pas stocké sur le profil, pas d'accès aux conventions) |
| CIN, passeport, date et lieu de naissance (champs de convention) | **Non** via profil candidat. Seulement dans la convention cosignée | Non | Seulement dans les `values` d'une convention de son établissement | Non |
| Établissement, département, spécialité, gouvernorat | Oui (profil candidat) | Spécialité et établissement (snapshot de la supervision) | Oui (convention) | Oui (`User`) |
| Compétences | Oui (liste et profil candidat) | Non | Non | Oui (`User`) |
| Bio et liens | Oui, tant que l'accès au profil est ouvert | Non | Non | Oui (`User`) |
| CV, métadonnées (`fileName`, `size`, `uploadedAt`) | Oui, tant que l'accès au profil est ouvert | Non | Non | Oui (`User.cv`) |
| CV, fichier | Oui via `cv-url` (règle du point 17) | Non | Non | Non (pas d'endpoint) |
| Clé S3 du CV | Jamais | Jamais | Jamais | Jamais |
| Date de création du compte (`createdAt`) | Non | Non | Non | Oui |

L'étudiant voit toutes ses propres données.

### 12.4 Seed

| Table | What the seed must write |
|---|---|
| `Users` | For each seeded student with a CV: `cvFileName`, `cvSize`, `cvUploadedAt`, **and the PDF object at `cvs/{userId}/cv.pdf`**. Remove `cvKey`. `bio` and `links` for a few users of any role |
| `Applications` | `cvAvailable` = true exactly when the student has `cvUploadedAt` |

### 12.5 Deployment

No new index, so no teardown. Deploy `auth` and `applications`, update the seed, and re-check the S3 notification filter of `report-ingest`. The bucket CORS must allow `POST` (upload) and `GET` (in-app PDF viewing) from the frontend origin. Existing student CVs are not migrated.

## Appendix A. Seed template, version 1

`seed.py` writes this structure as `CONV_TEMPLATE` `{etab}#v1` for every seeded institution (adding `etab`, `version = 1` and `createdAt`) and sets `SETTINGS.templateVersion = 1`. It is the exact body of `PUT /v1/templates/convention` (`ConventionTemplateInput`), modeled on the paper "Convention de stage". It has 5 required STUDENT fields and 13 required COMPANY fields.

**The 12 articles are placeholders: the team pastes the real legal text, no legal content is invented here.** The header lines, footer metadata (`FO-PFE-01`, `00`, `2026`) and the institution's STATIC values are placeholders to replace by the institution's real ones.

```json
{
  "header": {
    "lines": [
      "République Tunisienne",
      "Ministère de l'Enseignement Supérieur et de la Recherche Scientifique",
      "[Nom de l'établissement]"
    ]
  },
  "title": "Convention de stage",
  "sections": [
    {
      "id": "etab_origine",
      "title": "Établissement d'origine",
      "fields": [
        {
          "key": "orig_name",
          "label": "Établissement",
          "type": "text",
          "source": "STATIC",
          "value": "[Nom de l'établissement]",
          "required": false,
          "sensitive": false
        },
        {
          "key": "orig_address",
          "label": "Adresse",
          "type": "text",
          "source": "STATIC",
          "value": "(à renseigner par le responsable)",
          "required": false,
          "sensitive": false
        },
        {
          "key": "orig_phone",
          "label": "Téléphone",
          "type": "phone",
          "source": "STATIC",
          "value": "(à renseigner par le responsable)",
          "required": false,
          "sensitive": false
        },
        {
          "key": "orig_email",
          "label": "E-mail",
          "type": "email",
          "source": "STATIC",
          "value": "stages@etablissement.example",
          "required": false,
          "sensitive": false
        },
        {
          "key": "orig_representative",
          "label": "Représenté par",
          "type": "text",
          "source": "STATIC",
          "value": "(à renseigner par le responsable)",
          "required": false,
          "sensitive": false
        },
        {
          "key": "orig_representative_title",
          "label": "En qualité de",
          "type": "text",
          "source": "STATIC",
          "value": "(à renseigner par le responsable)",
          "required": false,
          "sensitive": false
        }
      ]
    },
    {
      "id": "etab_accueil",
      "title": "Établissement d'accueil",
      "fields": [
        {
          "key": "company_name",
          "label": "Raison sociale",
          "type": "text",
          "source": "AUTO",
          "binding": "company.name",
          "required": false,
          "sensitive": false
        },
        {
          "key": "company_address",
          "label": "Adresse",
          "type": "text",
          "source": "COMPANY",
          "required": true,
          "sensitive": false,
          "placeholder": "Rue, ville, code postal"
        },
        {
          "key": "company_phone",
          "label": "Téléphone",
          "type": "phone",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "company_email",
          "label": "E-mail",
          "type": "email",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "company_representative",
          "label": "Représenté par",
          "type": "text",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "company_representative_title",
          "label": "En qualité de",
          "type": "text",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        }
      ]
    },
    {
      "id": "eleve",
      "title": "L'élève stagiaire",
      "fields": [
        {
          "key": "student_full_name",
          "label": "Nom et prénom",
          "type": "text",
          "source": "AUTO",
          "binding": "student.fullName",
          "required": false,
          "sensitive": false
        },
        {
          "key": "student_email",
          "label": "E-mail",
          "type": "email",
          "source": "AUTO",
          "binding": "student.email",
          "required": false,
          "sensitive": false
        },
        {
          "key": "student_department",
          "label": "Département",
          "type": "text",
          "source": "AUTO",
          "binding": "student.department",
          "required": false,
          "sensitive": false
        },
        {
          "key": "student_specialty",
          "label": "Spécialité",
          "type": "text",
          "source": "AUTO",
          "binding": "student.specialty",
          "required": false,
          "sensitive": false
        },
        {
          "key": "student_level",
          "label": "Niveau d'études",
          "type": "text",
          "source": "STUDENT",
          "required": true,
          "sensitive": false,
          "placeholder": "Ex. 3e année"
        },
        {
          "key": "student_birth_date",
          "label": "Date de naissance",
          "type": "date",
          "source": "STUDENT",
          "required": true,
          "sensitive": false
        },
        {
          "key": "student_birth_place",
          "label": "Lieu de naissance",
          "type": "text",
          "source": "STUDENT",
          "required": true,
          "sensitive": false
        },
        {
          "key": "student_phone",
          "label": "Téléphone",
          "type": "phone",
          "source": "STUDENT",
          "required": true,
          "sensitive": false
        },
        {
          "key": "student_address",
          "label": "Adresse",
          "type": "text",
          "source": "STUDENT",
          "required": true,
          "sensitive": false
        },
        {
          "key": "student_cin",
          "label": "N° de la CIN",
          "type": "text",
          "source": "STUDENT",
          "required": false,
          "sensitive": true,
          "helpText": "Facultatif si vous fournissez un passeport"
        },
        {
          "key": "student_passport",
          "label": "N° du passeport",
          "type": "text",
          "source": "STUDENT",
          "required": false,
          "sensitive": true,
          "helpText": "Facultatif si vous fournissez une CIN"
        }
      ]
    },
    {
      "id": "encadrant",
      "title": "Réservé à l'encadrant en entreprise",
      "fields": [
        {
          "key": "supervisor_name",
          "label": "Nom et prénom",
          "type": "text",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "supervisor_title",
          "label": "Fonction",
          "type": "text",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "supervisor_email",
          "label": "E-mail",
          "type": "email",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "supervisor_phone",
          "label": "Téléphone",
          "type": "phone",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        }
      ]
    },
    {
      "id": "periode",
      "title": "Période du stage",
      "fields": [
        {
          "key": "start_date",
          "label": "Date de début",
          "type": "date",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "end_date",
          "label": "Date de fin",
          "type": "date",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "duration_weeks",
          "label": "Durée (semaines)",
          "type": "number",
          "source": "AUTO",
          "binding": "offer.durationWeeks",
          "required": false,
          "sensitive": false
        }
      ]
    },
    {
      "id": "sujet",
      "title": "Sujet",
      "fields": [
        {
          "key": "subject_title",
          "label": "Titre du sujet",
          "type": "text",
          "source": "AUTO",
          "binding": "offer.title",
          "required": false,
          "sensitive": false
        },
        {
          "key": "subject_objective",
          "label": "Objectif du stage",
          "type": "textarea",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        },
        {
          "key": "subject_environment",
          "label": "Environnement de travail",
          "type": "textarea",
          "source": "COMPANY",
          "required": true,
          "sensitive": false
        }
      ]
    }
  ],
  "articles": [
    {
      "id": "art1",
      "title": "Article 1 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art2",
      "title": "Article 2 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art3",
      "title": "Article 3 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art4",
      "title": "Article 4 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art5",
      "title": "Article 5 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art6",
      "title": "Article 6 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art7",
      "title": "Article 7 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art8",
      "title": "Article 8 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art9",
      "title": "Article 9 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art10",
      "title": "Article 10 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art11",
      "title": "Article 11 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    },
    {
      "id": "art12",
      "title": "Article 12 — [titre à remplacer]",
      "text": "[Texte juridique à coller par l'équipe : ne pas inventer le contenu]"
    }
  ],
  "signatories": [
    {
      "role": "ETU",
      "label": "L'élève stagiaire",
      "hint": "Signature de l'élève"
    },
    {
      "role": "ENT",
      "label": "L'entreprise d'accueil",
      "hint": "Signature et cachet de l'entreprise"
    },
    {
      "role": "RESP",
      "label": "Le responsable de l'établissement",
      "hint": "Signature et cachet de l'établissement"
    }
  ],
  "footer": {
    "code": "FO-PFE-01",
    "revision": "00",
    "edition": "2026"
  }
}
```