# commerce/

## Overview
Commerce domain services and session state isolation for transactional AI agents.

## File Index

| File | Role | Description |
|------|------|-------------|
| `__init__.py` | Package | Public export of session isolation components and gated services. |
| `spending_ledger.py` | Audit & Ledger | `SpendingLedgerEntry` and `SpendingLedgerStore` providing persistent spending audit records. |
| `budget_service.py` | Budget Governance | `CommerceBudgetService` orchestrating SpendGovernor state machine, budget limits, emergency freezes, and ledger entries. |
| `execution_receipts.py` | Audit & Ledger | `ExecutionReceipt` and `build_receipt`: the verifiable credential `commit_spend` returns for a committed spend — the governor's action digest, tool name, parameter fingerprint, timestamp and the external confirmation (the entry hash) bound together; plain values in, no dependencies. |

## Invariants
- **Role Crossover Prohibited**: A session ID registered for a consumer shopping flow cannot simultaneously operate as a merchant session, and vice versa.
- **Auditability**: All state modifications track `last_activity_at` in UTC.
- **Framework Protocol Binding**: Consumes `myrm_agent_harness.core.security.spend` and `myrm_agent_harness.backends.commerce` protocols directly.
- **Zero-Float Financial Safety**: All monetary values are managed strictly in USD Cents integer units.
