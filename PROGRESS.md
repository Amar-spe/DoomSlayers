# Foundation checkpoint
Draft for coordination with Parth. Start, operation and decision schemas are available.
Health is the only endpoint. Engine, planner, policy, registration and live proof are unavailable.
Python tests passed (3 tests with 6 rejection cases). Vite production build passed.

## Runtime contracts
Planner, Policy and Execution protocols are in backend/contracts/ports.py. Review descriptor fields and FACT_KEYS in runtime.py with Parth before integration. These interfaces do not run an engine.
