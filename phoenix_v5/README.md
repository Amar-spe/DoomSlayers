# Phoenix v5 · Customer recovery lab

This add-on uses the unmodified v4 application, engine, policy, verifier and dashboard. Build the existing frontend once and use one backend worker. From the repository root in Windows PowerShell with Python 3.12 and Node 22.12+ installed:

~~~powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
$env:PUBLIC_ORIGIN = 'http://127.0.0.1:8055'
$env:PHOENIX_LOCAL_PORT = '8055'
.venv/Scripts/python.exe -m uvicorn phoenix_v5.app:app --host 127.0.0.1 --port 8055 --workers 1 --no-access-log
~~~

Open http://127.0.0.1:8055/v5 for the lab or / for the original dashboard. On the integration branch the console and lab share PHOENIX_SIM_DB and PHOENIX_SESSION_DB. Set V5_SIM_DB and V5_SESSION_DB before launch to override both file locations for the integrated server. Use the same host for both views. Browsers share cookies across ports, so use a separate browser profile when running another v4 server concurrently.

The incident is synthetic. Each run uses four original bookings priced at INR 5,000 each. A ghost is a paid booking past its workflow deadline with incomplete business evidence. The scheduler and independent verifier run as in v4. Tests run with python -m pytest phoenix_v5/tests tests -q.

## Customer witness

The default local view compares a persisted pre-repair snapshot to the current customer projection. Local cards never claim external verification. For a live run, use the v4 presenter login at / before opening /v5. Set PHOENIX_LIVE, PRESENTER_SECRET, OLOSTEP_API_KEY and PHOENIX_PROOF_ORIGIN per the original README. Only expose the short-lived /proof/ route on the proof host. Use a dedicated synthetic environment. No external deployment is performed by the lab.

A paid live incident checks the affected booking before repair, the same booking after repair and a fresh journey. V5_SECOND_COUNTRY optionally adds a fourth fresh-page fetch with a two-letter uppercase country code. The proof page shows a synthetic concert booking with payment and delivery status and a per-fetch marker. The extractor checks all visible fields and the marker. An unavailable or contradictory result prevents verified closure. The dashboard links to hosted screenshots only when the API supplies a valid HTTPS Olostep subdomain URL. No screenshots are fabricated. External requests share the v4 provider limits and require explicit selection. See [Olostep Scrapes](https://docs.olostep.com/features/scrapes).

## Payment safety

The lab journals each original checkout in its own SQLite table in the same transaction as the simulated effect. Try duplicate charge submits a real duplicate insert inside a rollback-only savepoint. The guard rejects it even when the workflow effect is absent. Each distinct rejected demo request is counted once, up to eight per run. Fresh verification operations never count as customers or revenue.

### Customer impact
Only the four initial bookings count toward exposure at ₹5,000 each. Verification journeys are excluded. Recovered exposure measures confirmed fulfillment of previously overdue orders. All amounts are simulated.

### Judge challenge
Select a blocked queue, stopped worker, missing customer view or missing payment record. Blind mode makes a single random selection per request key and reveals it after completion. The planner sees observations only. A missing payment record should escalate for reconciliation because the independent charge journal already shows a debit.

### Incident receipt
After a terminal outcome, download JSON or print the customer ledger. The report includes the last proposed action, delivery and payment outcomes, witness observations and event hashes. Audit validity is checked against the local database at export time. This export is an unsigned snapshot and may include temporary provider screenshot links. Keep it within the demo team.

### Matched comparison
After the reveal, use Compare both approaches. A synthetic four-booking database is seeded with the selected fault and copied twice. The v4 offline benchmark runs a heartbeat responder and a delivery-aware responder with the same verifier. Results are cached per challenge. These trials measure simulated ticks and use no paid calls. A dash means no detection or no verified recovery.

With the server running offline on port 8055 and Chrome and Playwright installed, run `.venv/Scripts/python.exe -m phoenix_v5.browser_check` from the project root. Run the combined suite with `.venv/Scripts/python.exe -m pytest phoenix_v5/tests tests`.
