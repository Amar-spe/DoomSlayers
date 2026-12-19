# Foundation checkpoint
Draft for coordination with Parth. Start, operation and decision schemas are available.
Health is the only endpoint. Engine, planner, policy, registration and live proof are unavailable.
Python tests passed (3 tests with 6 rejection cases). Vite production build passed.

## Runtime contracts
Planner, Policy and Execution protocols are in backend/contracts/ports.py. Review descriptor fields and FACT_KEYS in runtime.py with Parth before integration. These interfaces do not run an engine.

## Fixture planner
LangGraph proposes one diagnostic, wait, escalation or evidence-backed queue unblock. No execution. LLM requests use labelled fallback until the provider is connected.

## Gemini planner
The engine must reserve a model call before each LLM step and pass updated counters.
Set GEMINI_API_KEY and GEMINI_MODEL only in the backend runtime. Missing configuration,
timeouts or rejected responses use labelled fixture decisions. The client constructor
was checked offline. Provider tests use a mock and do not establish live access.

## Policy integration
Use backend.policy.authorize with trusted workflowId, componentKinds, scopeVersion,
tick and externalMode in PolicyContext. Current templates use QUEUE_BLOCKED,
WORKER_STALLED and STALE_PROJECTION. Unknown repair prerequisites fail closed.
The engine must recheck state and consume approval atomically using action_fingerprint.
This pure decision cannot consume approvals or execute repairs.

## API checkpoint
Run one process. Sessions and fixed-minute rate counters persist in PHOENIX_SESSION_DB
(default phoenix_sessions.sqlite). Local browser origins are localhost or 127.0.0.1
on ports 5173 and 8000. Set PUBLIC_ORIGIN for an exact HTTPS origin.
POST /api/session with {} creates a guest room. A matching PRESENTER_SECRET in
the credential field creates a new presenter room and invalidates the old session.
Live starts stay disabled pending the durable provider quota gate. Engine routes
return 503 until the room-scoped dispatch adapter is connected. Parth has published
scheduler and storage, but no complete engine dispatch interface yet.

## Operator dashboard
Use a distinct APPROVER_SECRET for control and approval requests. Operator routes
authenticate each request, remove credentials and pass typed values to dispatch.
The engine must check room, revision, epoch and approval validity atomically.
Controls remain unavailable when engine state cannot be read. Operator route tests
use a mock dispatch adapter. The dashboard has not yet had a browser smoke test.

## Integrated offline demo
Integrated Parth commit 406b816. Start the API using Uvicorn with one worker and the Vite frontend.
Open a guest room and choose queueBlocked to see the worker timeline and customer results.
The engine uses PHOENIX_SIM_DB (default phoenix_sim.sqlite). Live providers are disabled.
Four repair cases restored original projections in integration tests. VERIFYING is pending
independent fresh journeys and recurrence checks. A room currently supports two active runs.

## Integrated verifier
The standard backend.main:app entry point now installs Parth's verified offline
runtime from eb69a8d. It supersedes the earlier pending-verification notes.
The frontend separates original and fresh checks and shows audit validity.
