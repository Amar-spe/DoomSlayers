# DoomSlayers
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
Start `python -m uvicorn backend.main:app --workers 1`. In a second terminal
run `cd frontend`, `npm ci` and `npm run dev`. Vite proxies /api to port 8000.
The health endpoint reports API availability separately from engine readiness.
