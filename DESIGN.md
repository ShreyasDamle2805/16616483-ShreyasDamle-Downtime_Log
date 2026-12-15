# Design

## 1. Approach

Unit-2 needs three things that pull against each other: quick capture by gloved operators, reliable attribution for budgets, and an audit trail that survives corrections. The slice separates them:

- **Capture** is fast, offline-capable and additive; nobody overwrites another person's answer.
- **Attribution** is deliberate: only a complete, aligned, supervisor-accepted claim is **tagged**.
- **Sign-off** freezes what was known at the cutoff, including uncertainty.
- **Correction** appends an amendment; signed history is never edited.

One local Python/FastAPI process serves HTTPS on `:8080`, using SQLite in WAL mode, server-rendered pages and small vanilla JavaScript modules with a service worker and IndexedDB. There is no Node build, CDN, external font or Docker. A script generates the self-signed certificate. Server-Sent Events update the live screen. Times are stored in UTC at second precision and shown in IST, which has no daylight saving.

## 2. Data and allocation

**Feed stops** are immutable: plant, machine, start, nullable end, unique source stop ID and raw payload. Ingestion accepts the sample JSON shape, ignores an identical redelivery, rejects conflicting reuse of a source ID, rejects an overlap with another stop on that machine as a data-quality conflict, and closes an open stop when an update supplies its end. There is no direct machine integration.

**Downtime segments** are the current non-overlapping attribution intervals for a machine. They cover the union of its stored feed stops, so no interval can be double-counted. Initially one stop is one segment. A supervisor may split a segment at an interior time or merge two same-machine segments whose boundaries touch. Edits retain source stop IDs and an operation history, require connectivity and check the segment version. A merge may cross a shift boundary; allocation still separates the shifts.

**Shift allocation** intersects each segment with fixed shift intervals and assigns exact elapsed seconds to each overlap. A business date is the date on which the shift starts: shift C on 10 November runs from 22:00 that day to 06:00 on 11 November. Total downtime is the clipped duration. Open stops are clipped at “now” for live figures and at a fixed cutoff for a snapshot. Allocation uses stop time, never claim-submission time.

The seeded **taxonomy** holds v3 reasons, sub-reasons and input rules as data. A claim retains its version and raw codes. Unknown codes or versions are preserved and flagged, never guessed, dropped or relabelled.

**Claims** are additive assertions about an interval or segment: actor, reason, optional sub-reason and details, client-generated ID, capture and receipt times. Saving does not demand every detail. Withdrawal or replacement is another recorded action; earlier claims remain in history. An incomplete claim, an unknown code or an interval misaligned by a later edit stays in review.

## 3. Four attribution states

Each current segment has one derived state; no interface sets it directly.

| State | Meaning | Counts as tagged? | In driver ranking? |
|---|---|---|---|
| **Tagged** | One aligned, complete claim has been accepted by a supervisor; no competitor exists. | Yes | Yes |
| **Provisional** | One non-conflicting claim is pending acceptance, incomplete, misaligned after an edit, or has an unknown code. | No | No |
| **Disputed** | Two or more active claims give different answers. Neither is preferred automatically. | No | No |
| **Untagged** | No active claim covers the segment. | No | No |

Equivalent claims are not a dispute; a supervisor may accept one attribution while retaining both authors. Completeness is checked against v3 when accepting: the required sub-reason, a comment of at least ten characters where required, and `PN-` plus five digits for waiting-for-material claims. Operators cannot assert supervisor-only planned-maintenance/no-production reasons.

A new competing claim turns a formerly tagged segment disputed until reviewed. A split creates children needing acceptance; a merge does not choose between conflicting former claims. Review shows every claim beside its exact interval.

For a shift, **% tagged = tagged downtime seconds ÷ total downtime seconds**, shown as not applicable when there is no downtime. Reports show tagged, provisional, disputed and untagged totals separately. “Biggest drivers” ranks tagged seconds only; provisional answers are visible as claims, not as budgeted causes.

## 4. Sign-off, amendments and audit

A supervisor signs off the whole plant for one business date and shift after it ends. Provisional, disputed or untagged work never blocks sign-off. The snapshot freezes the cutoff, segments, totals in all four states, tagged drivers, coverage and warnings for unresolved items. An open stop is frozen as at the cutoff and marked ongoing.

Snapshots and audit rows are append-only, protected by database triggers, content-hashed and hash-chained, with the chain keyed by a secret in `.env`. This exposes silent changes through the app or casual database edits; it cannot stop someone controlling both the database and signing secret.

A later acceptance, dispute resolution, structural correction or closure of an open stop is an **amendment**: append-only, immediate, and carrying actor, time, mandatory reason and before/after values. No second approver is required. The baseline remains intact; views show “signed + amendments”, the difference and a visible warning. Resolving a dispute recorded at sign-off moves that duration between states by amendment.

## 5. Offline capture and sessions

Login issues a tablet-scoped, secure, HTTP-only session. Offline, the person at the tablet selects their operator identity; each queued claim records that ID at capture. Sync is accepted when the tablet session is valid and the named operator is eligible for that cell. It authenticates the tablet, not each tap. This avoids credentials on shared devices; supervisor acceptance, visible authors and session revocation limit the risk.

The service worker caches only the application shell. IndexedDB holds the assigned cell's stops, v3 taxonomy and outbox, not PINs, reports or other cells. Claim creation and withdrawal work offline; structural edits, acceptance and sign-off need connectivity. Client-generated UUIDs make retries idempotent after a lost response. Actions sync sequentially; rejected ones remain visible for attention. Authenticated API responses are not cached, and logout clears local operational data. A tablet wipe or browser eviction can still destroy unsynced work.

## 6. Live view and edge cases

The manager's live view shows the current shift, state totals, tagged drivers and coverage. The server signals a refresh after committed changes; the page refetches an authorised report and falls back to polling if the stream fails. Offline work appears only after sync.

- **S-1003**, 13:40–14:25 on 10 November: 20 minutes in shift A, 25 in B.
- **S-1003 + S-1004**, M05, contiguous at 14:25: a 13:40–14:40 merge candidate, 20 minutes in A and 40 in B, retaining both source IDs.
- **S-1005**, 21:30–22:30: 30 minutes in B and 30 in C, both on business date 10 November.
- **S-1007**, 05:40–06:20: 20 minutes in C on 10 November and 20 in A on 11 November.
- **S-1006**, 22:50 with no end: ongoing until closed or frozen at a cutoff.
- **S-1008 + S-1009**, M21, contiguous at 10:03: a 10:00–10:41 merge candidate, 41 minutes in A.

Without v4 data or import tooling, a claim carrying an unknown v4 code stays provisional with the raw code visible until the seed is updated; it is never mapped to a similar label.
