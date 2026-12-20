# Phoenix AI

**A customer paid ₹5,000. The ticket worker is online. Where is the ticket?**

Phoenix follows a customer request from checkout to delivery. It detects when a booking stalls, investigates the cause, applies an allowed repair and checks that the customer can see the ticket. When payment evidence is missing, Phoenix escalates the case for review.

Built by **DoomSlayers**. All transactions, customers and incidents are simulated. The concert sandbox runs a real browser, a separate worker and a Redis queue.

[Hosted demo](https://phoenix-doomslayers.onrender.com) · [Run locally](#run-locally) · [Concert setup](phoenix_v6/README.md)

## Try the demo

Start at the console. **Continue as Guest** opens an isolated session with local planning and verification. A deployment configured for one concert at a time requires a presenter to start V6.

| Screen | What to try | What to look for |
| --- | --- | --- |
| Console · `/` | Select **Start simulation**, choose **Food delivery** and start a run. | Follow the investigation, repair decision and verification of the original requests and three new journeys. |
| Ticket recovery lab · `/v5` | Select **Blocked ticket queue** and **Start ticket incident**. When deliveries stall, select **Try duplicate charge**. | Four paid bookings represent ₹20,000 at risk. Watch the original bookings recover and confirm that the retry adds no charge. |
| Live concert sandbox · `/v6` | Select **Start concert** with both provider options off. After the first successful browser checkout, choose **Freeze cache**. | Compare the issued ticket in the ledger with the fan’s view. Look for **Resolved**, three successful new bookings and zero backlog. |

### Manage custom services

Choose **Register service**, enter a name and choose a workflow. Under **Services**, select **Remove** on a custom service and confirm **Remove service**. This frees a slot in your room and preserves completed runs and reports. Built-in services stay available. Finish active simulations before removing their service.

### Show why a heartbeat can miss the incident

In V5, select **Compare both approaches** after the run finishes. Two replays start with the same bookings and fault. One checks whether the worker is alive. The other checks delivery. Compare detection time, unresolved bookings and duplicates, then download the JSON receipt.

### Show when the system should stop

In V6, open **Book as a fan** to try a sandbox payment yourself. The QR code opens the same box office. Loopback URLs work only on the host computer.

Close the concert and start another. Choose **Payment conflict**. The expected verdict is **Escalated** because payment cannot be confirmed. Download the snapshot before closing. Each concert accepts one fault.

## How recovery works

1. **Observe.** A browser checks out and reads the visible ticket status. The next probe starts five seconds after the previous check.
2. **Diagnose.** Phoenix compares the browser result with payment records, ticket issuance, cache visibility, worker heartbeat and Redis queue activity.
3. **Decide.** Local rules or an optional Gemini planner propose an action. The server checks the evidence and allowed actions before applying a repair.
4. **Verify.** Phoenix rechecks the affected booking, runs three fresh journeys and checks for unfinished work. If external proof is required, missing evidence prevents a successful verdict.

| Component | Responsibility |
| --- | --- |
| [React console](frontend/) | Sign-in, simulation controls, incident history and verification |
| [FastAPI backend](backend/) | Sessions, simulation engine, policy, audit records and benchmarks |
| [Ticket lab](phoenix_v5/) | Customer impact, duplicate prevention, comparison and receipts |
| [Concert sandbox](phoenix_v6/) | Playwright checkout, SQLite ledger, Redis Streams worker and controlled faults |

## Run locally

### Docker

The [Dockerfile](Dockerfile) builds the UI and installs Redis and Chromium. From the repository root in PowerShell, run the following commands. The generated presenter password stays in the current shell. Guest mode works without entering it.

```powershell
docker build -t phoenix-demo .
$env:PRESENTER_SECRET = [guid]::NewGuid().ToString('N')
docker run --rm -p 127.0.0.1:8091:8091 -e PORT=8091 -e PRESENTER_SECRET -e PUBLIC_ORIGIN=http://127.0.0.1:8091 phoenix-demo
```

Open [Phoenix locally](http://127.0.0.1:8091). The container stores demo data locally. Removing it discards that data.

### Python and Node.js

Use Python 3.12, Node.js 22.12+ and Chrome. For V6, run a dedicated Redis 7+ instance on loopback port 6396. See the [concert setup guide](phoenix_v6/README.md) for the Redis command.

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r backend/requirements.txt -r phoenix_v6/requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
$env:PUBLIC_ORIGIN = 'http://127.0.0.1:8091'
$env:PHOENIX_LOCAL_PORT = '8091'
$env:PHOENIX_LIVE = '0'
.venv/Scripts/python.exe -m uvicorn backend.main:production_app --factory --host 127.0.0.1 --port 8091 --workers 1 --no-access-log
```

Use the exact origin above. Switching between `localhost` and `127.0.0.1` can cause **403 Origin rejected**. Keep one worker because the scheduler and active concert controllers share process memory. Check [API and engine readiness](http://127.0.0.1:8091/api/health) before the demo.

## Optional sign-in and live services

Set variables in the server environment before startup. Keep credentials out of Git and frontend builds. Google sign-in opens a standard session. Only presenters can select paid providers.

| Variable | Purpose |
| --- | --- |
| `PRESENTER_ID`, `PRESENTER_SECRET` | Presenter username (default `presenter`) and password. The Docker entry point requires a password. |
| `APPROVER_SECRET` | Separate credential for restricted operator actions. |
| `GOOGLE_CLIENT_ID` | Google web client ID. Register the exact browser origin in Google Cloud. |
| `PHOENIX_CONCERT_LIMIT` | Maximum concurrent concerts. Defaults to 3. Set to 1 for a presenter-only concert on a small instance. |
| `PHOENIX_LIVE` | Set to `1` to make configured providers available to presenters. Selecting them can use credits. |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini receives synthetic observations and proposes a command. The model override is optional. |
| `OLOSTEP_API_KEY`, `PHOENIX_PROOF_ORIGIN` | Olostep fetches short-lived synthetic proof pages from a public HTTPS origin with no trailing slash. |

**What Olostep proves.** The external fetch checks the expected booking snapshot before and after repair and on a fresh journey. The Playwright probe checks the interactive checkout. A local snapshot alone does not establish external verification. When using a separate proof host, forward only `GET /proof/{token}` to the same worker and keep those URLs out of access logs. Keep Redis private.

## Verify a build

Run these checks from the repository root in a fresh terminal after building the frontend.

```powershell
.venv/Scripts/python.exe -m pytest phoenix_v6/tests phoenix_v5/tests tests -q
.venv/Scripts/python.exe -m pytest tests/simulation/integration_check.py -q
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

For browser checks, use a dedicated local server with live providers off, the default concert limit and an isolated Redis instance. These checks create simulated bookings and inject faults.

```powershell
$env:PUBLIC_ORIGIN = 'http://127.0.0.1:8091'
.venv/Scripts/python.exe -m phoenix_v5.browser_check
.venv/Scripts/python.exe -m phoenix_v6.browser_check
```
