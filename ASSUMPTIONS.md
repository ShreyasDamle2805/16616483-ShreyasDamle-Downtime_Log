# Assumptions

These assumptions bound the vertical slice. Anything not stated here is outside the slice or must be confirmed before it is added.

## Plant, time and feed

- The deployment is Unit-2 only: six cells and 24 machines, with one shared tablet per cell. `plant_id` is stored on plant-owned records so a second plant does not require reshaping tables, but there is no plant switcher, per-plant timezone or configurable shift definition. Shifts A, B and C and IST are fixed.
- A business date is named after the day on which its shift starts. Shift C on a given date runs into the following morning. Display is in IST; storage and arithmetic use UTC and exact seconds.
- Total downtime for a shift is the sum of that machine's non-overlapping downtime intervals clipped to the shift. A feed stop that overlaps an existing stop on the same machine is rejected and flagged as a data-quality conflict, so overlapping time is never stored or counted twice. Contiguous stops remain separate unless merged.
- The feed is ingested as JSON matching the sample structure, with new stops, updates that close an open stop, or a repeated unchanged stop. Idempotency is keyed by source stop ID and payload. Real machine/PLC integration, streaming transport security and feed authentication are not designed here.
- A merge requires the same machine and exact adjacency (`next.start == previous.end`), including across a shift boundary. A split boundary must fall strictly inside a segment. Gaps prevent a merge. Structural edits are online supervisor actions.
- An open stop is reported up to the current time for live figures. A shift snapshot uses the earlier of the shift end and the snapshot time. A later feed update closing that stop creates an amendment rather than changing the snapshot.

## Claims and reporting

- An operator claim is **provisional** until a supervisor accepts it, even when all details are complete. Acceptance by a supervisor makes it **tagged**, provided the interval is aligned, the details satisfy the seeded v3 rules and there is no competing active claim.
- Every claim includes a sub-reason where the selected v3 reason offers one. Extra inputs required by v3 are a comment of at least ten characters for Controller/software and Tool broken, a comment for Program/drawing and Quality hold / Safety, and a part number matching `PN-` followed by five digits for Waiting for material. Operator roles cannot create the supervisor-only planned-maintenance/no-production reason; a supervisor may do so directly.
- Two different active claims on the same segment are **disputed**, even if one is incomplete. Withdrawing or superseding a claim removes it from the active set without erasing it from history. Equivalent claims from different operators are not a dispute; one attribution is accepted while retaining both authors.
- **Untagged** means no active claim. **Provisional** covers exactly one non-conflicting active claim that is incomplete, pending acceptance, stale after a structural edit or references an unknown taxonomy code. **Provisional**, **disputed** and **untagged** do not count as tagged.
- `% tagged` is tagged downtime seconds divided by total downtime seconds for the shift. It is displayed as not applicable when total downtime is zero. “Biggest drivers” uses tagged duration only. The term “verified” is not a claim state and is not used in the interface.
- A supervisor sign-off is unit-wide for one business date and shift and occurs after the shift ends. It is not blocked by unresolved state. Provisional, disputed and untagged time, open stops and their durations are recorded with warnings in the snapshot.
- A supervisor may amend after sign-off without a second approver. Each amendment needs a reason and records before/after values, actor and time. It applies immediately to the current view. The signed baseline is never rewritten. Manager-only approval, deletion of amendments and retrospective editing of audit entries are not supported.
- Audit signatures use a secret from `.env` and database triggers protect signed/audit rows. The threat model is an honest-but-fallible application user or casual database edit, not an administrator who controls the server, its secret and a copied database.

## Taxonomy

- v3 from the brief is seeded as reference data. The contents of v4 are not supplied, so this slice does not invent them, provide an import screen, schedule activation or migrate claims by label.
- A claim carrying an unknown version or code is stored intact and kept provisional with the raw code displayed. It cannot become tagged until the taxonomy seed is updated; it is never silently mapped to a similar label. Downstream reporting still shows that duration as provisional, not tagged.

## Offline use, identity and data on tablets

- Login establishes a tablet-scoped session. An operator identity is chosen locally for each offline capture and validated on sync only for existence and eligibility for the tablet's cell. This is attribution by declared identity, not proof of who tapped. PINs, password hashes and signing secrets never enter browser storage.
- Offline support covers viewing the already-cached stops for the assigned cell, creating claims and withdrawing one's own pending claim. Login, operator roster refresh, structural edits, acceptance, sign-off, taxonomy changes, reports and the live screen require connectivity.
- “Zero sensitive data” is read as no credentials, reports, other cells' data or personal information. The minimum operational cache necessarily contains current-cell machine stops, machine IDs, the taxonomy and pending claims. It is not encrypted at rest and is readable by someone who can inspect the tablet or browser profile. Logout clears it. A wipe, private-browsing cleanup or browser eviction can destroy unsynced work; no server copy exists until sync.
- If the tablet session expires or is revoked while work is queued, the outbox is retained and upload resumes only after a valid login. The design does not provide offline PIN verification or offline user switching with proof of identity.
- PIN login is demonstration-level authentication with hashed PINs, server-side roles and basic rate limiting. There is no SSO, MFA, password reset flow or integration with personnel systems.

## Delivery and runtime

- A single Python process runs on one local server and serves the PWA directly over HTTPS on `:8080`. All assets are local; the system does not need outbound internet access. Docker and a Node-based build are omitted to keep the slice runnable with one dependency set.
- A setup script generates a self-signed certificate; there is no local certificate authority. Browsers must be taken through the certificate warning, or the certificate must be trusted by the device. Service-worker installation requires a trusted secure context: if the target Android Chrome refuses to register it with an untrusted self-signed certificate, PWA installation and offline testing on that device remain limited until a trusted certificate is supplied. This is a known constraint of the reduced scope, not something the service worker can bypass.
- The seed includes the sample users, cells, machines, taxonomy and feed stops for demonstration. Evaluation begins from a reset seed. There is no production data migration or high-availability/replication design.
