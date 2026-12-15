# Unit-2 Downtime Log

A local, HTTPS-only Progressive Web App for recording CNC shop-floor downtime: fast tablet capture by operators (including while offline), a supervisor workbench for resolving claims and signing off shifts, and a live manager screen whose figures stay tied to an immutable signed baseline.

Built for the Q2 CNC Shop-Floor Downtime Log brief. The backend is Python/FastAPI with SQLite; the front end is server-rendered HTML, small vanilla JavaScript modules, a service worker and IndexedDB. There is no Node build step, CDN, external font or Docker requirement.

## What is implemented

- **Feed ingestion and shift allocation:** fixed IST shifts A (06:00–14:00), B (14:00–22:00) and C (22:00–06:00); exact overlap allocation; business date named for the day a shift starts; open-stop clipping; contiguous merge candidates; split/merge; overlapping or conflicting feed stops rejected.
- **Claims and disputes:** operators tag in two or three taps. Claims are additive; different claims on one stop become **disputed**, never last-write-wins. Completeness is checked against the seeded v3 taxonomy when accepting; incomplete or unknown-code claims stay **provisional**.
- **Four states only:** `tagged`, `provisional`, `disputed`, `untagged`. Only a complete, aligned, supervisor-accepted claim with no competitor is tagged. `% tagged = tagged downtime ÷ total downtime`. Drivers rank tagged seconds only.
- **Supervisor workbench:** review queue, accept a claim, tag directly (including supervisor-only reasons), split, merge, sign off, and append reasoned amendments after sign-off. Unresolved work does not block sign-off; it becomes a warning in the snapshot.
- **Audit trail:** signed snapshots are immutable, hash-chained and HMAC-signed with a secret from `.env`. Database triggers reject updates/deletes on signed records and audit rows. Corrections are append-only amendments with actor, time, reason and before/after summaries. The workbench and live screen show signed versus current.
- **Tablet PWA:** login, cell-scoped stops, fast tagging modal, IndexedDB snapshot/outbox, visible queued/rejected claims, sync controls, service worker shell cache and install manifest.
- **Live manager screen:** Server-Sent Events refresh, coverage bar, state breakdown, top tagged drivers, warnings, and signed-versus-current comparison with amendments.

## Quick start

Requires Python 3.11+ (tested on Python 3.11, Windows).

```bash
python -m venv .venv
# Windows (PowerShell):  .venv\Scripts\Activate.ps1
# macOS / Linux:         source .venv/bin/activate
python -m pip install -r requirements.txt
python run.py
```

`run.py`:

1. creates an ignored `.env` with a random `APP_SECRET` if one is missing;
2. generates an ignored self-signed certificate in `certs/` if missing;
3. creates and seeds `data/downtime.db` with the sample data if missing;
4. starts HTTPS on **https://localhost:8080** (and your LAN address on the same port).

Open **https://localhost:8080**, accept the browser warning for the local self-signed certificate, and sign in. On another device use `https://<server-lan-ip>:8080` and accept the same warning. The certificate includes `localhost`, the machine hostname and detected LAN IP addresses as subject alternative names.

Useful scripts:

```bash
python scripts/init_db.py            # create schema and seed if empty
python scripts/init_db.py --reset    # stop the server first: wipe the DB and reseed
python scripts/init_db.py --no-seed  # schema only
python scripts/make_cert.py --force  # regenerate the self-signed certificate
```

Manual start (equivalent to `run.py` once `.env`, the database and certificate exist):

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8080 \
  --ssl-certfile certs/cert.pem --ssl-keyfile certs/key.pem
```

`APP_SECRET` signs the audit chain. Changing it makes previously written audit entries fail verification, so keep the `.env` used for a database. `.env`, `.env.*` (except `.env.example`), `certs/`, `*.db` and Python environments are ignored by Git.

### Self-signed certificate and PWA caveat

The reduced scope uses a script-generated self-signed certificate, not a local CA. Desktop Chrome on `localhost` can use the service worker once the warning is accepted. A 2018 Android tablet may refuse to register a service worker for an untrusted self-signed certificate; if so, trust the certificate on that device or use a certificate the device already trusts. This is a deployment limitation of the slice, not something the app bypasses. See `ASSUMPTIONS.md` and ADR-005.

## Test credentials

| Name | PIN | Role | How to use |
|---|---|---|---|
| Ravi | `1111` | operator | Sign in with a shared tablet, e.g. **TAB-C2** |
| Meena | `2222` | operator | Shared tablet, e.g. TAB-C2 |
| Karthik | `3333` | operator | Shared tablet, e.g. TAB-C1 |
| Anitha | `4444` | supervisor | Desktop sign-in; uses `/supervisor` |
| Suresh | `5555` | manager | Desktop sign-in; uses `/live` (read-only oversight) |

These PINs are demonstration credentials. PINs are stored as PBKDF2 hashes; raw PINs are never stored server-side or in browser storage. Operators must sign in on a named shared tablet (`TAB-C1`…`TAB-C6`), and see/tag only that cell's stops. The tablet UI lets the operator at the tablet choose who is capturing each claim.

Seeded sample data is for **10 November 2026** (and S-1007 spills into 11 November). The date/shift pickers default to the busiest seeded shift (10 November, shift A for the workbench/live screen; TAB-C2 defaults to 10 November, shift B). The live screen and workbench work for any shift, including the current one.

## Pages

- `/login` — name, PIN and (for operators) shared tablet selection.
- `/tablet` — operator PWA. Shows the cell's stops for the selected date/shift, the four-state summary, queued items and the tagging modal.
- `/supervisor` — Anitha's workbench: summary, tagged drivers, warnings, merge candidates, review queue with claims and direct tagging, split controls, sign-off/amendments and the audit log.
- `/live` — Suresh's live screen: SSE updates, coverage, state bar, top tagged drivers, signed-versus-current table and amendments.

Use separate browser profiles or an incognito window when demonstrating two roles at once on one machine; cookies are shared within a normal browser profile and signing in elsewhere replaces that profile's session.

## Offline PWA test steps

The point of the test is to show that the page shell and current-cell state come from the tablet, that tags are saved in IndexedDB while disconnected, and that they sync once without duplicates when the server returns.

1. Start the server with `python run.py` and open `https://localhost:8080` in Chrome. Accept the certificate warning.
2. On `/login`, choose **Ravi**, PIN `1111`, tablet **TAB-C2**, and sign in.
3. Wait until the header badge says **Online** and the two M05 stops for 10 November shift B are visible. Keep this tab open.
4. Confirm the PWA shell is installed locally: open DevTools → **Application → Service Workers** and check that `/sw.js` is activated and running. Under **Application → Manifest**, the app should show the Downtime Log manifest and icons. If the current tab is not controlled yet, reload once while online. (The service worker caches only `/tablet` and its static shell, never API responses.)
5. Optional: click **Install app** if the browser offers it, or use the address-bar/install menu.

### Disconnect

Use either method:

- **Browser offline:** DevTools → **Network** → change *No throttling* to **Offline**. Keep the tab open.
- **Server down:** stop `run.py` with `Ctrl+C`. Keep the tab open. The page cannot reach the API, so the next action will queue; a reload of `/tablet` should be served by the service worker from its shell cache and show the last saved snapshot.

For the clearest test of the cached shell, reload once after disconnecting. `/tablet` should still render from the service worker cache with the **Offline** badge and cached stops. (A hard reload that bypasses the service worker is not part of the offline test.)

### Tag while disconnected

6. Tap **Tag this stop** on the first M05 stop.
7. Choose a reason, then a sub-reason. For example:
   - **Breaks → Tea/meal break**: no extra detail is needed, so tapping the sub-reason saves the claim immediately. With no connection it goes into the outbox.
   - **Machine breakdown → Electrical fault**: also saves immediately, three taps from the stop list.
   - **Waiting for material → Raw material unavailable**: enter a part number such as `PN-12345` and tap **Save claim**. You may also save without it; the claim is still queued and stays provisional until completed.
   - **Machine breakdown → Controller/software**: enter a short comment of at least 10 characters and save.
8. The **Queued on this tablet** card and the pending badge show the queued claim(s), with status *Waiting to sync* and a **Cancel** button. The corresponding stop card shows a *Queued on tablet* overlay. Reloading while still offline preserves the IndexedDB outbox.
9. To demonstrate the conflict path, queue a *different* reason for the same stop (e.g. enable operator **Meena** in the capture-as selector and tag the same stop as **Machine breakdown → Electrical fault**, or tag it again as Ravi with another reason while offline). Both queued claims remain separate; nothing is overwritten.

### Reconnect and verify sync

10. Re-enable the network in DevTools (or restart `python run.py` if you stopped the server). Click **Sync now** if the app has not already synced on the `online` event.
11. Queued claims disappear from the outbox; the header returns to **Online** and the stop card updates from the server. Claims that need review show **Provisional** or **Disputed**. If two different answers were queued for the same stop, it becomes **Disputed** and both authors are kept.
12. If a queued claim was rejected by the server (for example because a supervisor signed the shift while the tablet was offline), it remains visible with status *Rejected — not synced* and an error message; it is not silently dropped. **Discard** removes it from the tablet.
13. Retrying the same queued event is idempotent: each claim has a client-generated UUID; repeating sync returns the existing claim instead of creating a duplicate.

### Review, sign off and amend

14. In a separate browser profile or incognito window, sign in as **Anitha** (`4444`) and open `/supervisor`. Choose 10 November 2026, shift B (the shift fed by TAB-C2).
15. In the review queue, provisional and disputed segments appear first. Click **Accept this claim** on a complete claim, or open **Tag directly as supervisor** to choose a reason yourself (including supervisor-only *Planned maint / No prod*). Split a stop with **Split this stop**; merge touching machine stops from **Merge candidates**.
16. Click **Sign off shift**. Unresolved segments do not block sign-off: confirm the dialog and the snapshot records their totals and warnings. The signed baseline and hash appear immediately.
17. Make a correction after sign-off (accept/tag, split or merge). The workbench asks for a reason, calls the API, and reloads. The signed baseline stays unchanged; an amendment shows the actor, time, reason and before/after changes. The database triggers also reject direct SQL updates/deletes on signed records and audit rows.
18. Open `/live` as **Suresh** (`5555`) or Anitha. It connects to `/api/events` over SSE, shows **Live updates**, and refreshes within a moment of each committed action in another tab. Select the signed shift to see **Signed vs current**, coverage, top tagged drivers and amendment differences.

### If the server is stopped instead of using DevTools Offline

- Login cookies are valid for 24 hours and stay in the browser, so a restarted server on the same origin still recognises the tablet session.
- The browser's `navigator.onLine` may still report true when only the server is down. The tablet attempts the save, gets a network error, queues the claim automatically, and shows the Offline banner. **Sync now** after restarting uploads it. Restarting with `python run.py` keeps `.env`, `certs/` and `data/downtime.db`.

## Tests

```bash
python -m pytest -q
```

50 tests cover:

- shift allocation for S-1003, S-1005, S-1007, open S-1006, and the spillover of S-1006 into the next day;
- merge candidates for S-1003 + S-1004 and S-1008 + S-1009, source-ID retention, split and merge totals;
- ingestion idempotency, conflicting IDs, overlap rejection, closing open stops, late feed stops and system amendments;
- four claim states, conflicting claims, identical claims, incomplete claims, part-number/comment rules, supervisor-only reasons, unknown taxonomy codes, wrong tablet/cell and role checks;
- sign-off timing and uniqueness, unresolved sign-off warnings, post-sign-off amendments across one or two signed shifts, structural amendments and integrity failures after tampering;
- offline sync with chosen operator IDs, clock skew, partial batch failures, duplicate retries, stale cached intervals after split, signed-shift rejection, revoked and expired sessions;
- PIN login, HTTP-only cookie, rate limiting, mutation header, pages/assets, manifest/service-worker headers and SSE initial/change events.

An HTTPS smoke test of `python run.py` on port 8080 is described in `DECISIONS.md`.

## Architecture and files

```text
app/
  main.py                 FastAPI setup, pages, static files, manifest/service worker
  schema.sql              SQLite schema, immutability triggers
  seed.py                 Reference data and eight sample stops
  domain/                 time, taxonomy, claims, structure, reporting, sign-off, ingest, audit
  api/                    auth, tablet/sync, workbench, reports, SSE
  templates/              base, login, tablet, supervisor, live
  static/                 style.css, common.js, login.js, tablet.js, supervisor.js, live.js, sw.js,
                          manifest.webmanifest, icons/
scripts/
  init_db.py              schema/seed/reset
  make_cert.py            self-signed HTTPS certificate
tests/                    pytest suite
DESIGN.md                 design and invariants
ASSUMPTIONS.md            scope and assumptions
DECISIONS.md              status, ADRs, AI mistakes caught
PROMPTS.md                verbatim prompt log
run.py                    local HTTPS launcher on :8080
```

### Key rules

- `% tagged` = tagged downtime seconds ÷ total downtime seconds (N/A when total is zero).
- A segment is **tagged** only when one complete, aligned claim is accepted by a supervisor and no different active claim competes. Identical claims are not a dispute and keep both authors visible.
- A signed snapshot records all four states and warnings; later changes are amendments and the current view always shows the signed baseline beside the current figures.
- Offline authentication is tablet-session based: the operator ID chosen at capture is checked for eligibility, not proven. PINs are never cached on tablets. Supervisor acceptance and visible capture history limit the risk; see ADR-001.

### Known limits

- No local CA; self-signed certificate caveat above.
- No taxonomy v4 content or import tooling. Unknown codes are preserved and flagged provisional rather than guessed.
- `plant_id` is stored but there is no second-plant UI, configurable timezone or configurable shifts.
- No SSO, MFA or production identity integration.
- PINs and demo data are for evaluation; use trusted certificates, real identity and a managed backup before production.

See `DESIGN.md`, `ASSUMPTIONS.md` and `DECISIONS.md` for the reasoning and trade-offs.
