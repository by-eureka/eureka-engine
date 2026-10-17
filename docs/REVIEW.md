# Big-picture review

An adversarial pass over the whole platform against its objectives, repeated at every
milestone. Each row: where we stand, what is wrong or missing, what we do about it. Dates
are when the row was last checked.

## Objectives

1. **Open infrastructure**: an open-source, self-hosted, wire-compatible replacement for AXLE
   that researchers can run and trust, hosted at TACC for the community.
2. **Complete coverage**: every AXLE tool, library and Lean version.
3. **A platform mathematicians live in**: a workbench with a real Lean editor, a ledger of
   what was proved and run, and shareable structured formalization projects (Tao's ask),
   with the Eureka prover integrated rather than a separate app.
4. **Reliable and safe to expose**: untrusted Lean code in sandboxes, predictable latency,
   survives reboots, cannot be monopolized.

## Status and gaps (2026-10-17, night)

| Area | Status | Gap / risk | Action |
|---|---|---|---|
| API compatibility | All 16 tools match AXLE's live output on probes; official client and CLI work unchanged | Edge semantics only verified on a few dozen inputs per tool | Grow `tests/test_worker.py` from real user runs (the run history is a corpus) |
| Versions and libraries | 14 of 19 environments built and smoke-tested; 5 resident, others rotated out for disk | A non-resident environment answers "Unknown environment" to the API | `/v1/catalog` and the Environments page now show all 19 with availability; storage (300 GB) makes all resident |
| Workbench | Live at /app/: editor, prove, runs, proofs, files, projects, environments, docs, status, API | Real-browser check (Playwright) passes on every route; sign-in round trips and realtime still only exercised by code review | `tests/browser/run.sh` after each deploy; add a signed-in scenario with a test account |
| Cohesion | One portal at /app/* with one design; prover folded in as Prove; /tools/* redirects | Landing page and 404 page still use the older style | Restyle landing and 404 with the portal's system |
| Collaboration | Projects: shareable read-only blueprints with dependency graphs, progress, snapshots | View-only: collaborators cannot edit, comment or claim declarations | Next: shared projects (members), per-declaration notes and claims, change feed |
| Latency | Warm workers answer in 20 to 300 ms; one request per container | A burst beyond the warm pool waits ~8 s per replacement; a new image's first run waits for unpacking | Keep warm pools sized to usage (settings); pre-run each new image once after building |
| Long requests | Gateway completes them and records the run | Cloudflare cuts the connection at 100 s; the client never sees the result | Clients may send `X-Request-Id`; the run is stored under it, and the workbench can recover the result from history by that id |
| Abuse | Concurrency caps per identity; sandboxes without network | Until today no rate limit: 10 anonymous workers could be kept busy forever | Per-minute rate limits (60 anonymous, 600 authenticated) |
| Reboot | Gateway, Caddy, tunnel and worker were started by hand | A reboot took everything down | systemd user units (`eureka-engine`, `eureka-web`) start the existing scripts at boot |
| Source of truth | Everything committed locally in `~/eureka-engine` (website in `~/eureka-web`, not a repository) | No remote; a disk failure loses the code | Push to a public remote under the project's organization (needs the user's account) |
| Secrets | Service key and DB password in `.secrets`, never committed | Gateway reads the website's service key file | Acceptable on one machine; separate keys per service when split |

## How to run the review

Re-read the objectives, then for each area ask: if a mathematician used this for a week, what
would stop them; if an adversary used it, what would they break; if the machine died, what would
we lose. Update the table, fix what can be fixed in the session, and leave the rest as explicit
actions with owners.
