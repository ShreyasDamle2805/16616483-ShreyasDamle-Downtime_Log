# Prompt Log

Verbatim record of every operator prompt sent for this assessment, in chronological order. Assistant replies and tool calls are not operator prompts and are not reproduced here.

## Prompt 1 — 15 December 2026

> Read the Candidate Brief PDF in this folder. First, give me a concise implementation plan covering the tech stack, folder structure, core features, and edge cases. Do not write application code yet—just create .gitignore (ignoring .env and node_modules/venv), DESIGN.md, ASSUMPTIONS.md, DECISIONS.md, and PROMPTS.md (with this prompt logged), and wait for my approval to build.
>
> Attached file: `C:\Users\PC\Downloads\Q2 Downtime Log Candidate Brief.pdf`

## Prompt 2 — 15 December 2026

An application-generated notice that Plan mode had ended preceded this operator prompt in the same turn. It was not operator-authored and is not reproduced as a prompt.

> Plan approved with these changes:
> 1. Offline sync auth: use a tablet-scoped session issued at login; each queued event records the operator ID chosen at capture time; the server accepts events if the tablet session is valid. Document the trade-off in DECISIONS.md.
> 2. Do NOT block sign-off on unresolved disputes. Record them as "disputed" in the snapshot with a warning; later resolution is an amendment.
> 3. Treat S-1003 + S-1004 (M05, contiguous across 14:25) as a merge candidate alongside S-1008 + S-1009, and cover S-1005 (30 min B, 30 min C) in the allocation examples.
> 4. Use four claim states: tagged, provisional, disputed, untagged. Drop the term "verified". "% tagged" = tagged duration / total downtime duration.
> 5. Reduce scope: self-signed certificate from a script (no local CA), plant_id column only (no configurable timezone or shifts), no taxonomy import tooling (seed v3 as data, flag unknown codes), minimal core tests.
> 6. Build order: ingest and shift allocation with tests, tagging and disputes with reports, sign-off and amendments, PWA offline queue, live screen, README.
>
> Then create ONLY: .gitignore (ignore .env, node_modules, venv, .venv, __pycache__, *.db, certs/), DESIGN.md (1-2 pages), ASSUMPTIONS.md, DECISIONS.md (skeleton: What works / What partly works / What I did not do, ADR template, Where the AI was wrong and how I caught it), and PROMPTS.md. Log every previous prompt I sent, plus this one, verbatim in PROMPTS.md. Use UK English. No application code. Then stop and wait.

## Prompt 3 — 15 December 2026

> Proceed with the plan and tell me the next steps that you have to do as well

## Prompt 4 — 15 December 2026

> now push the changes in the repo

## Prompt 5 — 15 December 2026

> build the full backend first - db, seed and cert scripts, all domain logic, api routes, pin login, offline sync, and sse. add pytest tests for all the edge cases and run them.

## Prompt 6 — 15 December 2026

> awesome, backend looks solid and 50 tests pass. now finish the rest in one go: build the lightweight html templates and vanilla js pwa for the tablet (login, fast 2-3 tap tagging, indexeddb outbox/sync controls, service worker, manifest), supervisor workbench (review queue, accept/tag, split/merge, sign-off, amendments, audit log), and manager live screen (sse live updates, coverage, top drivers, signed vs current). also write README.md with setup, test credentials, and offline test steps, update DECISIONS.md and PROMPTS.md with my prompts, verify the server starts cleanly on :8080, check git status to make sure .env and secrets are ignored, and commit and push.

## Prompt 7 — 15 December 2026

> PS D:\16616483-ShreyasDamle-Downtime_Log> cd 16616483-ShreyasDamle-Downtime_Log
> PS D:\16616483-ShreyasDamle-Downtime_Log\16616483-ShreyasDamle-Downtime_Log> git add .
> PS D:\16616483-ShreyasDamle-Downtime_Log\16616483-ShreyasDamle-Downtime_Log> git commit -m "Added SUBMISSION.md"    
> [main 66223b4] Added SUBMISSION.md
>  1 file changed, 1 insertion(+)
>  create mode 100644 SUBMISSION.md
> PS D:\16616483-ShreyasDamle-Downtime_Log\16616483-ShreyasDamle-Downtime_Log> git push
> Enumerating objects: 4, done.
> Counting objects: 100% (4/4), done.
> Delta compression using up to 8 threads
> Compressing objects: 100% (3/4), done.
> Writing objects: 100% (3/3), 794 bytes | 794.00 KiB/s, done.
> Total 3 (delta 1), reused 0 (delta 0), pack-reused 0 (from 0)
> remote: Resolving deltas: 100% (1/1), completed with 1 local object.
> To https://github.com/ShreyasDamle2805/16616483-ShreyasDamle-Downtime_Log.git
>    6d110bd..66223b4  main -> main. Please check the status and if anything not attached or pushed yet, do so.
