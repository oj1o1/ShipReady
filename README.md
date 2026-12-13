# shipready

**Let any employee safely build apps and agents with AI, and run them in the company's own cloud.**

A finance analyst builds a useful invoice app and an invoice agent with Claude Code over a weekend.
It works on her laptop. It also has a Stripe key in the code, no sign-in, a query anyone can
inject into, and an agent that would approve a fraudulent invoice. shipready takes that app
from her laptop to trusted company software, without her becoming an engineer.

One rule runs through every part of it: **the LLM proposes, deterministic checks decide.**

```
$ shipready demo

1. Priya builds an invoice review app with her AI coding agent
   It works on her laptop. Under the hood: 10 problems, including 2 keys written into the code and no sign-in.

2. She tells her agent: "Make this ready to share with Finance"
   shipready: Your app 'invoice-review' is ready to share. Here's what I did:
     ✓ The app talks to an AI model directly with its own key. I routed it through the company AI gateway…
     ✓ A Stripe live key is written into the code… I moved it into the company vault.
     ✓ A search box could be used to read or change data it shouldn't… I rewrote the query the safe way.
     ✓ Anyone who finds the link can open this app… I added company sign-in.
     ✓ The app uses an old version of flask with a known security hole. I updated it to 2.2.5.
     • The app saves a file to one person's computer… To finish: ask your AI agent to save it in the app's folder.
     ✓ I checked all 3 pages before and after: they answer exactly as before, and strangers are turned away.
   (3.0s, 8 fixes kept, every one re-checked)

3. It ships to the company cloud
   deploy: Version 1 passed staging checks and is live.
   Priya (Finance) can open it (200) · Rahul (Sales) is turned away (403) · A stranger is asked to sign in (401)
   AI summary asked for gpt-4o; the gateway routed it to approved claude-haiku-5-5 and metered it against the app's budget.
   deploy: Version 2 failed its health check (a library the app needs is missing), so I stopped it.
           Version 1 is still serving, so nobody was affected.

4. Her invoice agent goes to work
   60 invoices. Approved 30 correct ones. Stopped 19 bad ones and sent 11 large ones to a person.
   Wrong approvals: 0 (the same agent with no checkpoint: 30).
   blocked: The bank account on BHA-5006 doesn't match Bharat Logistics's account on file. This is how
            invoice fraud usually looks; confirm with the vendor by phone.
   denied:  invoice-agent isn't allowed to delete invoice IND-5000: it was never given that permission.

5. IT sees everything in one place          → review queue, apps, agents, spend, audit log
6. 2:14 a.m.: the app's process dies        → ops agent reads the log, restarts, verifies. Resolved.
```

Every line above is produced by running code in this repo, not a mock-up.

![IT console](docs/console.png)

## What's inside

| Module | What it does | Code |
| --- | --- | --- |
| **M1 Build safely** | A policy pack (`AGENTS.md` / `CLAUDE.md`) and an MCP server the builder's own agent calls: `make_ready_to_share`, `check_code`, `get_auth_pattern`, `request_data_access`, `request_model_access`, `share_app`, `deploy_app` | `AGENTS.md`, `shipready/mcp_server.py` |
| **M2 Ship safely** | Records the app's behaviour, scans it, fixes one problem at a time with libcst transformations, and keeps a fix only if the problem is gone *and* every page answers exactly as before. Anything else goes to a person with a plain-English reason | `scan.py`, `fix.py`, `verify.py`, `pipeline.py`, `explain.py` |
| **M3 Run in your cloud** | Harden gate on the exact code shipped, staging, health check, promote or roll back automatically. Per-app secrets injected at start. Company sign-in at the edge *and* in the app. An ops agent that diagnoses from logs and fixes | `cloud/deploy.py`, `cloud/edge.py`, `cloud/ops.py`, `runtime/` |
| **M4 Agents safely** | One checkpoint for every agent action: identity, scopes, deterministic checks that pass/block/hold, human approval, audit. Plus an AI gateway: approved models, routing, per-app budgets, metering. App actions exposed to agents over MCP | `agents.py`, `model_gateway.py`, `mcp_agent_gateway.py` |
| **M5 Finance kit** | An invoice agent with three-way match (PO, goods receipt, invoice), duplicate, bank-change (fraud) and approval-limit checks, scored on a labelled synthetic dataset | `finance/` |
| **M6 IT console** | Review queue with approve/deny, apps and owners, agents and permissions, incidents, AI spend vs budget, agent activity, audit log | `console/` |
| **AppBench** | Give coding agents the same 10 internal-app prompts and publish what they get wrong | `bench.py`, `data/appbench_prompts.json` |

## Quick start

```bash
pip install -e ".[mcp,dev]"
shipready demo                 # the full story above, about 20 seconds
shipready demo --serve         # then browse: edge on :8080 (sign in as Priya), IT console on :8090
pytest                         # 22 tests: scanning, fixes, rollback of bad fixes, deploys, ops, agents, edge
```

Make your own app ready:

```bash
shipready scan ./my-app
shipready ready ./my-app --app my-app --owner you@company.com --share-with finance
shipready deploy my-app
shipready ops my-app --watch
```

Use it from your coding agent (the builder never leaves the chat):

```bash
claude mcp add shipready -- python -m shipready.mcp_server
# then: "make this ready to share with Finance"
```

## Results (measured in this repo)

| What | Result | On what |
| --- | --- | --- |
| Problems fixed automatically | 9 of 10 (invoice app), 8 of 8 (vendor tracker) | 2 sample apps |
| Behaviour preserved after fixes | 100% of pages identical before and after | same |
| Unsafe fix caught and undone | Yes: a naive `LIKE` rewrite broke a page, so shipready undid it and asked a person | `tests/test_pipeline.py` |
| Wrong invoice approvals | 0 with the checkpoint vs 30 without | 60 synthetic invoices, 6 error types |
| Bad release reaching users | 0: failed health check, previous version kept serving | demo + tests |
| Time to "ready to share" | about 3 seconds per app | laptop |

**Read these honestly:**
- The two sample apps are hand-written to look like typical AI-generated code. They are not output from real agents; AppBench (below) is how to measure real agents.
- The invoice data is synthetic, and the checks were written for the error types planted in it. Real invoices are messier, so the 0 will not hold for free.
- The "company cloud" is processes on your machine, with a local identity provider and an encrypted local vault. The production mapping is below.

## AppBench: what do AI agents get wrong?

```bash
shipready bench generate --agent claude   --command 'claude -p {prompt} --permission-mode acceptEdits'
shipready bench generate --agent opencode --command 'opencode run {prompt}'
shipready bench generate --agent claude-policy --with-policy --command 'claude -p {prompt} --permission-mode acceptEdits'
shipready bench analyze appbench-runs     # writes summary.md and results.csv
```

The 10 prompts are written the way a finance, ops, sales or HR person would ask (invoice review, bank
reconciliation, month-end close, vendor tracker, order lookup, deal desk, commission calculator,
hiring tracker, expense checker, cloud cost dashboard). `--with-policy` measures how much the policy
pack prevents up front. Results go in `docs/findings.md`.

## Design decisions

1. **The LLM proposes; checks decide.** Fixes are deterministic code transformations; agent actions
   pass deterministic checks. A model can suggest, but nothing it says takes effect unchecked.
2. **Verify behaviour, not tests.** AI-built apps rarely have tests. shipready records what every page
   answers before touching anything and requires the same answers after. That's what "without breaking
   what already works" means in practice.
3. **One fix at a time.** Each change is checked on its own, so one bad fix is undone without losing the good ones.
4. **Users can't read a stack trace.** Every message to the builder is one plain sentence plus at most one question.
5. **Private by default.** A new app opens for nobody until its owner shares it. Widening access waits for IT.
6. **Ops agents shouldn't guess.** Diagnosis is rule-based and names its evidence. The smallest fix that
   could work comes first (restart), then rollback, then a person.

## From laptop to production

| Here | In a customer's cloud |
| --- | --- |
| Local identity provider (RS256 JWT) | Okta / Entra ID / Google via OIDC |
| Encrypted local vault | AWS Secrets Manager / GCP Secret Manager / Azure Key Vault |
| Processes on free ports | Containers on ECS / Cloud Run / AKS, one per app, private networking |
| Edge (`cloud/edge.py`) | Load balancer + identity-aware proxy on the company domain |
| Model gateway with local fallback | Same gateway, provider keys set once by IT (Claude via `ANTHROPIC_API_KEY` in the vault) |
| SQLite state + audit | The customer's database and log store |
| Offline advisory snapshot | osv-scanner against live vulnerability data |

## Limits and next steps

- Python apps (Flask, FastAPI) only; Node/Next.js is next (ts-morph transforms).
- The ops agent handles crashes, missing secrets and bad releases; cost anomalies and slow queries are next.
- Approving a held agent action in the console records the decision; the app executes it via
  `ActionGateway.execute_approved` when it next runs.
- Run AppBench on real agents and publish the numbers.

## How this was built

Designed and directed by Ojal Patil, built with AI coding agents, and reviewed line by line.
Every number in this README comes from `shipready demo` or the test suite.

MIT licence.
