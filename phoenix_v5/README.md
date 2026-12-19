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

Open http://127.0.0.1:8055/v5 for the lab or / for the original dashboard. This server has its own phoenix-v5.sqlite and sessions-v5.sqlite files. Use the same host for both views. Browsers share cookies across ports, so use a separate browser profile when running another v4 server concurrently.

The incident is synthetic. Each run uses four original bookings priced at INR 5,000 each. A ghost is a paid booking past its workflow deadline with incomplete business evidence. The scheduler and independent verifier run as in v4. Tests run with python -m pytest phoenix_v5/tests tests -q.
