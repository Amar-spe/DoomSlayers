# Concert sandbox

Use the integration/v4 branch. Build the existing console once with Node 22.12+ and use Python 3.12, Chrome and a dedicated loopback Redis 7+ instance. Run from the repository root in PowerShell.

~~~powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -m pip install -r backend/requirements.txt -r phoenix_v6/requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
~~~

Run Redis in a separate terminal with a dedicated data directory. On Windows the tested local setup uses the Redis for Windows MSYS2 port. The binary is outside Git. A Linux or Docker Redis instance with its published port restricted to loopback also works.

~~~powershell
redis-server --bind 127.0.0.1 --port 6396 --protected-mode yes --appendonly yes
~~~

Start one server process. The default test mode makes no provider calls. Separate browser profiles avoid cookie collisions between servers on different ports of the same host.

~~~powershell
$env:PHOENIX_LIVE='0'
$env:PHOENIX_LOCAL_PORT='8062'
$env:PUBLIC_ORIGIN='http://127.0.0.1:8062'
$env:PHOENIX_REDIS_PORT='6396'
$env:PHOENIX_SIM_DB='.venv/sim8062.sqlite'
$env:PHOENIX_SESSION_DB='.venv/sess8062.sqlite'
$env:PHOENIX_TICKET_DB='.venv/v6-8062.sqlite'
.venv/Scripts/python.exe -m uvicorn backend.main:production_app --factory --host 127.0.0.1 --port 8062 --workers 1 --no-access-log
~~~

## Demo

1. Visit http://127.0.0.1:8062 and select Live concert sandbox. The original console and /v5 ticket lab remain available in the same app.
2. Start a concert. Chrome submits a simulated ₹5,000 checkout and reads the visible ticket. A healthy cycle waits five seconds before repeating. One monitor runs per concert, up to three concerts in this local process.
3. Select Freeze cache. Open Book as a fan in another tab immediately and complete a sandbox checkout. The SQL ledger can show an issued ticket while the website still shows Processing. The duplicate button submits the same checkout identifier.
4. Follow the investigation. Phoenix compares browser observations with payment confirmation, Redis consumer lag, pending jobs and heartbeat. A bounded action must match the measured evidence. An allowed repair must pass the same booking, three new browser journeys and a backlog check. Download the snapshot before closing.
5. Close the concert and try another fault. Stop worker terminates the isolated Python consumer. Block queue pauses consumption while the heartbeat continues. Other controls exercise a slow response, HTTP 503, hidden ticket, deferred SQL write, simulated issuer outage or missing payment confirmation. Payment conflict leaves an unissued booking pending for manual review. Surprise me hides the selected fault until the verdict.
6. Monitoring ends on the first incident verdict or after 20 minutes. The shop link grants sandbox booking access for up to 30 minutes or until closure. Local QR links only work on the host computer. Do not expose judge endpoints or Redis publicly.

## Evidence limits

SQLite stores the charge and outbox. Redis Streams carries ticket jobs with acknowledgment after processing. Reprocessing cannot issue the same SQL ticket twice. Redis keys expire. The in-memory controller, logs and judge sessions are intended for a single demo server. The SQL booking ledger persists. No real payments, external ticket vendor or production credentials are required.

For an authorized live demo, follow the parent README's presenter setup. The two paid switches are independent. Gemini receives measured facts and can propose one command. Local policy can veto it. Olostep reads short-lived synthetic booking proof pages for the affected booking before and after recovery, the last fresh booking and optionally V5_SECOND_COUNTRY. Only expose the proof path at the configured HTTPS proof origin. These pages reflect booking data and cache state. Chrome tests actual browser interaction, layout visibility and response time. An external proof mismatch leaves the run incomplete. The local snapshot option never contacts Olostep.

## Checks

Build the frontend before importing the integrated test server. Run these from a separate terminal without server database overrides. Use an isolated test server for browser checks.

~~~powershell
.venv/Scripts/python.exe -m pytest tests phoenix_v5/tests phoenix_v6/tests -q --basetemp ".venv/check-$([guid]::NewGuid())"
.venv/Scripts/python.exe -m pytest tests/simulation/integration_check.py -q --basetemp ".venv/check-$([guid]::NewGuid())"
$env:PUBLIC_ORIGIN='http://127.0.0.1:8062'
.venv/Scripts/python.exe -m phoenix_v5.browser_check
.venv/Scripts/python.exe -m phoenix_v6.browser_check
~~~

CHECK_FAULTS can restrict the v6 browser test to a space-separated list of fault IDs or blind. The v6 mock provider tests reject unsafe actions and contradictory customer evidence without spending credits.

## Bounded live verification

Use only after authorizing provider usage. Save fresh GEMINI_API_KEY and OLOSTEP_API_KEY values in the ignored .env.live file at the repository root. Set PHOENIX_PROOF_ORIGIN there or in the process environment to a public HTTPS origin routing only to 127.0.0.1 port 8064. Never tunnel the console, Redis or the booking API.

With the production assets built and Redis running, run the following from the root for one frozen-cache incident.

~~~powershell
.venv/Scripts/python.exe -m phoenix_v6.live_check --live both
~~~

The local app runs on 8063. A separate listener on 8064 accepts only GET requests for short-lived proof pages. The check uses a temporary presenter session and temporary databases, disables regional verification, and attempts one Gemini decision and up to three Olostep observations. It checks the original booking before and after recovery, three fresh browser bookings, three distinct receipts and a cleared queue. A failed prerequisite can stop the run before all provider calls. Close any external tunnel when done. The gemini option replaces Olostep with local evidence.
