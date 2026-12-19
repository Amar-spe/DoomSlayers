# DoomSlayers

[Integrated console, v5 ticket lab and v6 live concert setup](phoenix_v6/README.md)

# Self-Healing
### Restoring a failing service and verifying recovery

## THE CHALLENGE

A service can appear healthy while users are unable to complete a routine operation. The application may open normally, yet a request disappears after submission or remains pending indefinitely.

Separate components can report success even when the complete user journey has failed.

Operators face a difficult choice when the cause is unclear. An intervention might restore one function while disrupting another, and a short-lived improvement can mask a recurring fault.

The system has limited permission to make changes, so some situations require a human decision before recovery can continue.

For example, in a simulated ticketing service, visitors can browse events and select seats. After checkout, some users see a confirmation page but receive no ticket.

The dashboard shows normal traffic. A few delayed tickets arrive together, while new orders are still getting stuck and support requests keep coming in.

## EXPECTED OUTCOME

Build an agent that investigates a failure in an isolated test service, takes authorised corrective action and verifies that the affected operation works again.

If recovery is unsafe or incomplete, it should explain the remaining problem to an operator.

Keep all changes within the simulation.

## EXPECTED TECH STACK

*Suggested tools only. Teams may choose alternatives.*

| Component | Technology |
|---|---|
| Test service | Docker Compose with FastAPI or Express |
| Service monitoring | Prometheus, Grafana or OpenTelemetry |
| Agent workflow | LangGraph or a custom agent runtime |

## Phoenix v4 development

Use Python 3.11 or 3.12 in an isolated environment. From the repository root run
`python -m pip install -r backend/requirements.txt`, then `python -m pytest tests/api`.
For both labs, build the frontend first. Start `python -m uvicorn backend.main:production_app --factory --workers 1`. In a second terminal
run `cd frontend`, `npm ci` and `npm run dev`. Vite proxies /api to port 8000.
The health endpoint reports API availability separately from engine readiness.

## Offline demo and checks

Use one Uvicorn worker and open the Vite URL on localhost port 5173.
Open a guest room, select Ticket booking and queueBlocked, then start a run.
Watch the accepted operations, repair decision, effects and visible tickets.
The verifier checks the original operations and three sequential fresh operations.
Wait for the recurrence watch to finish before reporting RESOLVED. Download
the snapshot for the event history, decision, verification results and audit status.

For a second incident choose E-commerce and workerStopped. The selected run
determines which controls apply. For restrictedRepair configure APPROVER_SECRET
in the backend environment before startup, distinct from PRESENTER_SECRET.
Never store credentials in source files. The default runtime uses offline fixtures.
Live Gemini and external proof are disabled in the demo.

Run the backend regression suite with python -m pytest -q tests and the HTTP
smoke suite separately with python -m pytest -q tests/simulation/integration_check.py.
From frontend run npm test and npm run build. The HTTP suite uses temporary
databases and includes a real scheduler test. It does not drive a browser.

For a browser smoke test, install the optional Python playwright package and
Chrome and build the frontend. Run
`python -m tests.e2e.browser_smoke` from the root. It uses temporary databases
and checks food delivery recovery through the built dashboard.

## Running the integrated application locally

Use Python 3.12 and Node 22.12 or newer in the 22.x line. From the repository root in PowerShell, install dependencies and build the dashboard.

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

The production build runs on one local origin with a single simulation scheduler.

```powershell
$env:PUBLIC_ORIGIN = 'http://127.0.0.1:8011'
$env:PHOENIX_LOCAL_PORT = '8011'
.venv/Scripts/python.exe -m uvicorn backend.main:production_app --factory --host 127.0.0.1 --port 8011 --workers 1
```

Open http://127.0.0.1:8011 and continue as a guest. The app uses synthetic fixtures and local SQLite storage. Live providers are disabled by default. Keep credentials out of source control.

### Opt-in Gemini recovery and Olostep proof

Set backend environment variables before launching one worker. Never use Vite variables for credentials.

| Variable | Purpose |
|---|---|
| PHOENIX_LIVE | Set to 1 to allow presenter-only provider options. |
| PRESENTER_SECRET | Required to sign into a presenter room. Use a distinct APPROVER_SECRET for restricted actions. |
| GEMINI_API_KEY | Enables Gemini as an optional planner. |
| GEMINI_MODEL | Optional model name. Defaults to gemini-3.5-flash-lite. |
| OLOSTEP_API_KEY | Enables the proof client when a proof origin is configured. |
| PHOENIX_PROOF_ORIGIN | HTTPS origin without a trailing slash serving this worker's /proof/ route. Distinct from PUBLIC_ORIGIN, which controls browser requests. |

Sign in as a presenter and open Start simulation. Explicitly select Gemini, Olostep, or both. Guests can only run offline fixtures. A local-only installation can use Gemini without publishing anything. Olostep requires an externally reachable HTTPS origin. If setting up a separate proof host, route only GET /proof/<token> to the same worker and disable proxy access logs for that path. Do not publish the local console or any secrets. Proof tokens expire after 60 seconds or when the request ends, whichever comes first.

Gemini receives synthetic facts and a narrow action list. The engine binds the target and evidence locally, then enforces authorization and any required operator approval. Rejected or unavailable live proposals escalate without silent fixture substitution. Olostep checks a synthetic status marker at diagnosis, after repair and for the last fresh journey. This proves that an external fetch returned the expected synthetic snapshot. It does not test a real merchant site. Missing required evidence blocks resolution. View call states and receipt IDs in Verification.

Per-provider hourly limits are 12 attempts per room and 60 per database. Three failures in one minute pause that provider. A run permits at most eight model and four external attempts. Unknown outcomes remain charged. Run the network-mocked checks with `python -m pytest tests/simulation/test_live.py -q`.

For development, use two fresh terminals with PUBLIC_ORIGIN unset. Run the API with ` .venv/Scripts/python.exe -m uvicorn backend.main:production_app --factory --host 127.0.0.1 --port 8000 --workers 1` and the UI with `npm.cmd --prefix frontend run dev -- --host 127.0.0.1 --port 5173 --strictPort`. If both builds run concurrently, set distinct PHOENIX_SIM_DB and PHOENIX_SESSION_DB file paths for each backend.

### Checks

```powershell
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m pytest tests/simulation/integration_check.py -q
npm.cmd --prefix frontend test
.venv/Scripts/python.exe -m pip install playwright
$env:PYTHONPATH = $pwd.Path
.venv/Scripts/python.exe tests/e2e/browser_smoke.py
```

The browser check requires Chrome and a built dashboard. It uses a temporary database and a free loopback port.
