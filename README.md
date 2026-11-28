# ShopMate — a multi-agent commerce assistant on AWS

A chat-only shopping assistant. You talk to it in plain language; it searches products, manages a cart, places orders,
tracks shipments, starts returns and answers policy questions. Behind the chat, an **orchestrator agent** hands each request
to one of five **specialist agents** (product search, orders, policy, shipping, support).

```
Browser ── CloudFront ──┬─ /      React site (S3)
                        └─ /api/* Backend API (Lambda, streaming) ── Cognito login
                                       │
                                       ▼
                          Orchestrator agent (AgentCore Runtime)  ←→  AgentCore Memory, Bedrock Guardrails
                                       │  A2A (agent-to-agent)
          ┌───────────┬────────────────┼──────────────┬───────────┐
       product      orders           policy        shipping     support        (5 specialist agents, AgentCore Runtime)
       search          │               │               │           │
                       └──── AgentCore Gateway (MCP, Cedar policy: refunds > $200 need a human) ────┘
                                       │
                                  Tools Lambda ── Aurora Serverless v2 (PostgreSQL + pgvector)
                       policy agent ── Bedrock Knowledge Base (S3 Vectors)
```

Models run on **Amazon Bedrock**. Everything is infrastructure-as-code (**AWS CDK**, Python) and deploys from **GitHub Actions**.
The product catalogue is 2,000 real products from the [Amazon Berkeley Objects](https://amazon-berkeley-objects.s3.amazonaws.com/index.html)
dataset (CC BY 4.0, © Amazon.com); prices and stock are synthetic.

---

## 1. Make it yours

Everything personal lives in **`assistant.config.yaml`**: app name, display name, tagline, region, models, theme.
Your **`OWNER`** name makes every AWS resource yours: resources are named `shopmate-<owner>-…` and tagged `Owner=<owner>`,
so deployments of different students never collide.

> **OWNER rules:** 3–12 characters, lowercase letters and digits only (no hyphens), unique to you — e.g. `priya07`.

## 2. Run it on your laptop

You need Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 20, and (optionally) Docker.

```bash
uv sync                                   # Python dependencies
cd frontend && npm ci && cd ..            # web app dependencies
# Fully offline (JSON store, local tools) - still needs AWS credentials with Bedrock access for the models:
USE_GATEWAY=off REPO_BACKEND=json scripts/dev.sh start
cd frontend && npm run dev                # open http://localhost:5180
scripts/dev.sh stop
```

Tests (no AWS needed): `uv run pytest -q`. The same suite on Postgres: `make db-up && make test-pg`.
Smoke tests (10 golden conversations): `uv run python scripts/smoke.py`.

## 3. Deploy to AWS with GitHub Actions

Your instructor gives you an **AWS IAM user + access keys**. You only do this once:

1. **Create your own repository** from this code and push it (your own copy, e.g. `github.com/<you>/ShopMate`).
2. **Set your OWNER.** Repository → *Settings → Secrets and variables → Actions → **Variables***: add `OWNER` (e.g. `priya07`).
   Optional variables: `AWS_REGION` (default `us-east-2`), `RUNNER` (see below).
3. **Add your keys.** *Settings → Environments → New environment* named **`aws`**, then add two **environment secrets**:
   `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.
4. **Deploy.** *Actions → deploy → Run workflow* (it also runs on every push to `main`). It runs a preflight check, the tests,
   builds the web app and the container images, deploys six stacks and smoke-tests the live site with a temporary user.
   The first run takes about 25–30 minutes (Aurora and CloudFront are slow to create).
5. **Open the app.** The URL is in the run's **summary** (a `https://….cloudfront.net` address). Sign up with your email.

The deploy builds ARM64 images. The default runner (`ubuntu-24.04-arm`) is native and fast. If your repository is private and your
plan has no ARM runners, set the variable `RUNNER=ubuntu-latest`; the workflow then builds under QEMU (slower, same result).

### Remove everything

*Actions → destroy → Run workflow*, and type your OWNER name to confirm. It deletes all six stacks (including the database, roles,
logs and secrets), then **scans the account for anything with your prefix and fails if something is left**. Do this when you are done:
the database and CloudFront cost money while they exist.

## 4. Use your own AWS account instead

The code contains no account ids. In your own account you need, once: an IAM user with access keys (admin is fine in your own account),
`npx aws-cdk bootstrap aws://<account>/<region>`, **Bedrock model access** for the models in `assistant.config.yaml` (and the embedding model),
and optionally CloudWatch **Transaction Search** (so agent traces appear in *CloudWatch → GenAI Observability*). The deploy workflow's
**preflight** step checks all of these and tells you exactly what is missing. You pay the AWS bill.

## 5. What it costs

Roughly **$4–6 per student per day** while in use (mostly model calls, ~$0.05 per chat turn, plus Aurora while active). Aurora
**pauses when idle**, so a forgotten deployment costs about $1 per month — but **destroy it** when you finish.

## 6. How it works (for your resume and your interviews)

- **Agents:** Strands Agents; the orchestrator reaches specialists over the **A2A protocol** (signed with SigV4) on **AgentCore Runtime**.
- **Tools:** MCP tools behind **AgentCore Gateway** (IAM auth). Business rules live in **AgentCore Policy (Cedar)** — one rule file,
  `contracts/policies.json`, drives both the cloud policy and the local emulator.
- **Data:** Aurora Serverless v2 PostgreSQL through the **RDS Data API** (no VPC, no NAT); checkout is a single transaction, so stock can never go negative.
- **Search:** hybrid — keyword + **pgvector** semantic search with Titan embeddings (`scripts/eval_search.py` measures it).
- **Safety:** Bedrock **Guardrails**, server-side customer scoping (the model cannot choose whose data it reads), per-user rate limits, Cognito JWT checks.
- **Memory:** AgentCore Memory (short- and long-term), so the assistant remembers you across logins.
- **Observability:** OpenTelemetry → **AgentCore Observability** (one trace per request across all agents). Locally: `scripts/trace_viewer.py`.
- **Delivery:** GitHub Actions (`ci`, `deploy`, `destroy`), CDK, and a cleanup sweep that proves teardown.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| Preflight: *OWNER is invalid* | Set the `OWNER` repository variable (3–12 lowercase letters/digits). |
| Preflight: *credentials do not work* | Re-enter the two secrets in the **`aws`** environment (not repository secrets). |
| Preflight: *model cannot be invoked* | Enable model access in the Bedrock console for your region. |
| Preflight: *CDK is not bootstrapped* | Ask your instructor, or run the bootstrap command above in your own account. |
| Deploy fails on a resource that already exists | Another deployment uses your OWNER name — choose a different one. |
| Replies take 15–60 s | Expected today: several agent hops plus cold starts. Traces show where the time goes. |

## Attribution

Product data: Amazon Berkeley Objects, © Amazon.com, licensed [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
