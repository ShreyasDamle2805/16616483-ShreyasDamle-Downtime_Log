# Decisions

> Living record. Update the status summary at each milestone and add an ADR when a decision changes. The final entry must distinguish what runs from what was intended.

_Last updated: 15 December 2026 — backend milestone._

## Status summary

### What works

- Backend running over HTTPS on `:8080`: SQLite schema, seed data, self-signed certificate script, startup script, feed ingestion, fixed-shift allocation, four-state claims, disputes, supervisor acceptance, split/merge, sign-off snapshots, append-only amendments and integrity checks.
- PIN login with hashed PINs, HTTP-only sessions, roles, tablet-scoped offline sync with per-event operator IDs, idempotent retries and partial-batch rejection, plus live SSE refresh.
- All 50 pytest tests pass across allocation, ingestion, claims and disputes, sign-off and amendments, offline sync, authentication and SSE; an actual `python run.py` process answered `/healthz` over HTTPS.

### What partly works

- The product is backend-only at this milestone. The browser pages, PWA shell, service worker, IndexedDB outbox, live screen UI and README are not built yet.
- Offline sync is fully available as an API, including stale-interval handling, but has no tablet UI to drive it yet.

### What I did not do

- No frontend or installable PWA yet; the next build stages are the PWA offline queue, live screen UI and README.
- Deliberately excluded from the slice: local certificate authority, Docker, Node build pipeline, configurable timezones/shifts, plant switcher, taxonomy import or activation tooling, v4 content, offline structural edits, offline sign-off, second-person approval for amendments and production identity integration. See `ASSUMPTIONS.md`.

## ADR template

### ADR-NNN: Title

- **Status:** Proposed | Accepted | Superseded by ADR-NNN
- **Decision:** What was chosen.
- **Alternatives:** What else was considered.
- **Why:** The trade-off and evidence.
- **Revisit if:** The condition that would justify changing the decision.

## ADRs

### ADR-001: Offline sync uses a tablet-scoped session and capture-time operator ID

- **Status:** Accepted
- **Decision:** Login issues a tablet-scoped session. Each queued event records the operator ID chosen at capture time. The server accepts the event when the tablet session is valid and the operator is eligible for the tablet's cell; it does not require that operator to authenticate that event.
- **Alternatives:** Require the original operator's individual session at sync; verify a PIN or store an offline credential on the tablet; make tagging online-only.
- **Why:** Tablets are shared, connectivity drops for a shift and tablets are wiped without warning. Storing offline credentials conflicts with keeping credentials off shared devices, and online-only tagging loses the downtime record. A declared operator keeps attribution useful while supervisor acceptance prevents an unaccepted claim from becoming tagged. The cost is that the operator ID is an assertion, not proof of who tapped; a valid tablet session can submit an event naming another eligible operator. Capture author, receipt time and reviewer remain visible so this can be investigated.
- **Revisit if:** An audit or disciplinary process needs per-event proof of identity, or misuse of declared identities is observed. A device-bound key with per-user re-authentication, or online-only attribution, would then be required.

### ADR-002: Sign-off records unresolved work as warnings

- **Status:** Accepted
- **Decision:** A supervisor can sign off after the shift ends even when segments are provisional, disputed or untagged. The snapshot records each state and a warning; later resolution is an amendment.
- **Alternatives:** Block sign-off until every segment is tagged; silently omit unresolved time; let sign-off itself convert provisional claims to tagged.
- **Why:** Blocking would delay the shift record and pressure staff into choosing a wrong reason merely to finish. Omitting uncertainty would overstate coverage, and automatic conversion would turn an unreviewed guess into an authoritative number. The snapshot remains an honest statement of the state at cutoff, with `% tagged` showing how much is usable as tagged duration.
- **Revisit if:** Plant policy requires a supervisor to attest only complete attribution. Even then, a separate “signed with exceptions” state is preferable to forcing a reason.

### ADR-003: Claims are additive and signed history is append-only

- **Status:** Accepted
- **Decision:** Operator claims never overwrite one another. Conflicting active claims produce a disputed segment. Signed snapshots and audit entries are immutable; post-sign-off corrections are hashed, append-only amendments with a mandatory reason, shown alongside the original.
- **Alternatives:** Last-write-wins on a shared record; mutable signed totals with an edit log; revision approval by a manager before effect.
- **Why:** Last-write-wins loses the disagreement, especially when offline edits arrive later. A mutable total cannot prove what was signed. Requiring a second approver would stop the supervisor fixing a discovered mistake. Immediate, attributed amendments keep correction possible while preserving the original and the difference.
- **Revisit if:** Governance requires dual control for particular changes, such as corrections affecting a closed financial period. Those changes could require approval without freezing ordinary corrections.

### ADR-004: Four states with acceptance gating “tagged”

- **Status:** Accepted
- **Decision:** Segment state is derived as tagged, provisional, disputed or untagged. Only a complete, aligned, supervisor-accepted claim with no competitor is tagged. `% tagged` is tagged duration divided by total downtime. Driver rankings use tagged duration only.
- **Alternatives:** Treat every submitted claim as tagged; add separate “verified” and “incomplete” categories; report parent reason codes without sub-reasons.
- **Why:** Four states give the manager one unambiguous measure of usable attribution while keeping raw claims visible. A separate verification vocabulary was confusing in planning and added states without adding behaviour. Incomplete claims remain valuable evidence but do not enter cost drivers.
- **Revisit if:** A reporting requirement needs a distinct quality grade above tagged, or supervisor acceptance proves too slow for shift-end review. The first response should be bulk review tools, not redefining coverage.

### ADR-005: Direct HTTPS with a generated self-signed certificate

- **Status:** Accepted
- **Decision:** Serve the PWA on port 8080 using a script-generated self-signed certificate and no local CA. Keep all assets local.
- **Alternatives:** Locally trusted CA; reverse proxy with automatic certificates; plain HTTP for the LAN.
- **Why:** It removes certificate-authority setup and external dependencies from the 90-minute slice while keeping transport encrypted. The accepted cost is a browser trust warning and a possible refusal by Android Chrome to register a service worker until the certificate is trusted.
- **Revisit if:** The target tablets cannot install or run the PWA offline with the self-signed certificate. A locally trusted certificate or managed device certificate is then necessary.

## Where the AI was wrong and how I caught it

| Stage | What the AI proposed | How it was caught | Correction |
|---|---|---|---|
| Plan approval | Syncing offline work only under the same operator's session that captured it. | The candidate pointed out the shared-tablet handover problem: a later login would strand earlier queued work or credit it incorrectly. | Tablet-scoped session with the operator recorded at capture; trade-off recorded in ADR-001. |
| Plan approval | Blocking sign-off until disputes were resolved. | The candidate identified that this prevents the supervisor signing the shift and correcting a discovered issue the next morning. | Sign-off records disputes with a warning; resolution is an amendment (ADR-002). |
| Plan approval | Introducing a “verified” tier and treating “tagged” as merely any captured claim. | The candidate fixed the vocabulary to four states and defined `% tagged` explicitly, preventing the UI and reports from counting accuracy inconsistently. | Four derived states and one coverage formula (ADR-004). |
| Plan approval | A local CA, configurable plant timezone/shifts, taxonomy import tooling and broader tests. | The candidate reduced scope to what could be delivered reliably in the round. | Self-signed certificate, `plant_id` column only, seeded v3 data with unknown-code flags, minimal core tests (ADR-005 and `ASSUMPTIONS.md`). |

### Backend implementation

| Stage | What the AI got wrong | How it was caught | Correction |
|---|---|---|---|
| Seed and metadata | Counted the open stop S-1006 in every shift from its start until now, producing about a hundred date/shift picker options. | The first seeded metadata smoke check printed the whole range instead of the sample dates. | Picker selection counts an open stop only in its starting shift and the current shift; reports still allocate every shift the open interval genuinely overlaps. Test asserts the picker stays small. |
| Allocation test | Expected 11 November shift A to contain only S-1007's 20 minutes. The still-open S-1006 also runs from 06:00 into that shift. | `test_shift_allocation_examples` failed with 4800 seconds instead of 1200. | Kept the correct report logic and corrected the test to expect S-1006's 60-minute spillover as ongoing, making the edge case explicit. |
| Test dependency | `requirements.txt` allowed FastAPI 0.109 while pytest used httpx 0.28; Starlette's TestClient in that combination raised `TypeError` before any test ran. | The first pytest run failed during client construction. | Raised the FastAPI minimum to 0.115 (with Starlette 0.40+), upgraded the local environment and reran the suite. |
| Amendment arithmetic | Expected 15 tagged minutes out of 70 to show as 20.0% rather than 21.43%. | `test_post_signoff_resolution_needs_reason_and_creates_amendment_without_changing_baseline` failed on the percentage assertion. | Corrected the test expectation; the report's division was already right. |

Future entries must describe real defects or misleading suggestions and the test or observation that exposed them; they must not be invented for completeness.
