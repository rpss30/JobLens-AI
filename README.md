# JobLens

Job-market intelligence for Canadian tech roles. It ingests live postings from
employer ATS boards, extracts the skills each one asks for, and scores how well
a resume matches — returning per-skill evidence for every match and every gap.

**[Live demo](https://joblens-ai.duckdns.org/)**

![Ranked job matches with skill fit](assets/screenshots/job-cards.png)

![Market insights](assets/screenshots/market-insights.png)

## Architecture

```
ATS boards           37 employers hiring in Canada, on Greenhouse, Lever and Ashby
    │
    ▼
Ingestion            per-provider normalizers, 3-tier deduplication
    │                (stable ID → source URL → visible identity),
    │                Canada-aware location filtering
    ▼
Skill extraction     Groq (openai/gpt-oss-120b) at temperature 0, against a
    │                validated JSON contract with versioned prompts and
    │                per-skill confidence
    │                  └── falls back to a deterministic skill dictionary
    ▼
Validation           8 checks; bad postings are dropped, an unreliable refresh is blocked
    │
    ▼
PostgreSQL ──► FastAPI ──► match engine ──► Next.js frontend
```

The weekly refresh runs in GitHub Actions. It re-fetches every board, re-extracts
only the postings whose description changed, and merges the result once 8
automated data checks have run. A single bad posting is dropped; the refresh is
blocked only when the data as a whole cannot be trusted.

The match engine weights skills by role-specific market demand, separates
required from preferred, and parses stated experience requirements. Job search
supports keyword, filtered and semantic modes. Resumes can be pasted in for a
fit summary; resume text is never written to logs, and a test asserts it.

## Tech stack

Python 3 · FastAPI · PostgreSQL · Alembic · Next.js · TypeScript · Docker · AWS Lightsail

## Skill extraction quality

Scored against 12 short hand-labelled examples in `data/evaluation/`:

| Extractor | Precision | Recall | F1 |
| --- | ---: | ---: | ---: |
| Groq (hosted) | 93% | 90% | about 91% |
| Deterministic dictionary (fallback tier) | 95.0% | 78.1% | 80.0% |

```bash
venv/bin/python scripts/evaluate_skill_extraction.py                   # dictionary
venv/bin/python scripts/evaluate_skill_extraction.py --provider groq   # needs GROQ_API_KEY
```

A hosted model need not answer the same way twice, so Groq's scores can move a
little between runs.

## Run locally

```bash
cp .env.example .env          # add GROQ_API_KEY
docker compose up --build
```

The frontend is at `http://localhost:3000`, the API at `http://localhost:8000`.

## Tests

```bash
venv/bin/pytest -q                                  # backend
cd frontend && npm run test && npm run typecheck    # frontend
```

The suite is offline-first: no test calls a live ATS board or a hosted model.

## Deploy

```bash
cd deploy/lightsail/terraform
terraform init && terraform validate
terraform apply                                     # approval gate: review the plan
deploy/scripts/deploy_production.sh
```

Pushing to `main` deploys automatically once tests, type checks and security
scans pass, with ordered migrations and rollback on failure.
