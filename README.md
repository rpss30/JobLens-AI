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
Skill extraction     Canada: Groq (openai/gpt-oss-120b) at temperature 0
    │                Early career: a fine-tuned 1.5B model, run in the refresh
    │                  └── both fall back to a fixed skill dictionary
    ▼
Validation           8 checks; bad postings are dropped, an unreliable refresh is blocked
    │
    ▼
PostgreSQL ──► FastAPI ──► match engine ──► Next.js frontend
```

The weekly refreshes run in GitHub Actions. They fetch the postings again, extract
skills only where a description is new or has changed, and publish the result once
8 automated data checks have run. A single bad posting is dropped; a refresh is
blocked only when the data as a whole cannot be trusted.

The match engine weights skills by role-specific market demand, separates
required from preferred, and parses stated experience requirements. Job search
supports keyword, filtered and semantic modes. Resumes can be pasted in for a
fit summary; resume text is never written to logs, and a test asserts it.

## Tech stack

Python 3 · FastAPI · PostgreSQL · Alembic · Next.js · TypeScript · Docker · AWS Lightsail

## Fine-tuned skill extractor

JobLens runs its own small model as well as calling a hosted one. I fine-tuned
Qwen2.5-1.5B with LoRA on 194 postings labelled by `gpt-oss-120b`, reduced it to
4-bit (3.1 GB to 1 GB), and run it on an ordinary GitHub Actions machine, with no
graphics card and no cost per posting.

Scored on 50 postings checked by hand and kept out of training:

| Extractor | Recall | Precision | F1 |
| --- | ---: | ---: | ---: |
| Base model, before training | 37.7% | 60.0% | 40.6% |
| Skill dictionary alone | 56.8% | 93.0% | 68.6% |
| Fine-tuned model alone | 62.4% | 83.5% | 68.7% |
| **Fine-tuned model and dictionary, as used** | 72.3% | 88.1% | **78.3%** |
| Groq `gpt-oss-120b`, the teacher | 89.5% | 90.9% | 88.6% |

The model alone only matches the dictionary, but each finds skills the other
misses. It sometimes invents skills, so any the posting never names are dropped.
Groq is still better, so Canada postings keep using it, and existing Groq labels
are never replaced.

[Download the model](https://huggingface.co/rpss30/joblens-skill-extractor) ·
[Training, results and limits](docs/model-card.md) ·
[Training notebook](notebooks/train_skill_extractor.ipynb)

To score the saved Groq labels yourself, without calling Groq:

```bash
venv/bin/python scripts/evaluate_skill_extraction.py --provider saved_groq \
  --evaluation-path data/evaluation/hand_checked_cases.json
```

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
