# FeedbackIQ

**AI-powered customer feedback intelligence — from raw text to a categorized analytics dashboard.**

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](backend)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](frontend)
[![TypeScript](https://img.shields.io/badge/TypeScript-6.0-3178C6?logo=typescript&logoColor=white)](frontend)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-database-4169E1?logo=postgresql&logoColor=white)](backend)
[![OpenAI](https://img.shields.io/badge/OpenAI-structured%20outputs-412991?logo=openai&logoColor=white)](backend/app/prompts)
[![scikit-learn](https://img.shields.io/badge/scikit--learn-knowledge%20distillation-F7931E?logo=scikitlearn&logoColor=white)](backend/app/services/ml_classifier_service.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

FeedbackIQ turns raw customer feedback — a single note, a pasted batch, or a CSV/XLSX file of
thousands of rows — into a categorized analytics dashboard. One AI pass tags each item with
**category, sentiment, emotion, theme, urgency, severity, business impact, and intent**.

A local ML model, distilled from GPT's own past classifications, handles the categories it's
confident about on its own. GPT is only called for the rest — cutting cost and latency at
scale, without changing what the dashboard shows.

---

## Features

- **Flexible ingestion** — single entry, pasted multi-feedback blob, or CSV/XLSX upload,
  all through the same pipeline.
- **Rich AI classification** — one structured call per batch tags category, sentiment,
  emotion, theme, urgency, severity, business impact, intent, confidence, an explanation,
  and a suggested action.
- **Hybrid ML + LLM classification** — a local model handles category for feedback it's
  confident about; GPT only runs on the rest. See
  [Hybrid ML + LLM Classification](#hybrid-ml--llm-classification).
- **Live processing pipeline** — an animated 8-stage stepper so uploads show real progress.
- **Duplicate & contradiction detection** — theme-aware duplicate grouping and
  opposite-sentiment contradiction flags, no embeddings required.
- **Analytics dashboard** — KPIs, sentiment/category/emotion breakdowns, top themes, a bug
  leaderboard, feature-request ranking, and an AI-generated "Key Signals" summary.
- **Auth & roles** — cookie-based JWT auth, admin-approval gate on signups, role-gated
  admin panel.
- **Prompt evaluation harness** — a hand-labeled gold dataset with scored before/after
  reports per prompt revision. See [Evaluation](#evaluation).

---

## Tech stack

| Layer | Stack |
|---|---|
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS v4, Framer Motion, Recharts, TanStack Query, Zustand, React Router |
| **Backend** | FastAPI, SQLAlchemy 2.0, Alembic, Pydantic v2, cookie-based JWT auth |
| **Database** | PostgreSQL |
| **AI** | OpenAI structured outputs (strict JSON schemas), versioned prompt modules with few-shot examples |
| **ML** | `scikit-learn` (TF-IDF + Logistic Regression), `joblib` — local student model, see below |
| **Ingestion** | FastAPI `BackgroundTasks`, `openpyxl` (XLSX), `rapidfuzz` (fuzzy pre-filter) |

---

## Architecture

```mermaid
flowchart LR
    U([User]) -->|single note, paste,<br/>or CSV/XLSX| API[FastAPI]
    API -->|save rows| DB[(PostgreSQL)]
    API -.->|kicks off| PIPE

    subgraph PIPE["Background pipeline — the 8-stage stepper"]
        direction TB
        A[Reading File] --> B[Cleaning Data]
        B --> C[Removing Duplicates]
        C --> D{"Running AI:<br/>ML confident on category?"}
        D -->|yes| D1["ML: category<br/>+ keyword estimates for the rest"]
        D -->|no| D2["GPT: full classification"]
        D1 --> E[Extracting Themes<br/>dedup + contradictions]
        D2 --> E
        E --> F[Generating Summary]
        F --> G[Saving Database]
        G --> H[Dashboard Ready]
    end

    PIPE --> DB
    DB --> DASH[Dashboard API]
    DASH --> FE[React Frontend]
```

Every prediction is stored in a **versioned** `ai_predictions` table (never overwritten) — a
partial unique index keeps exactly one active prediction per row, so re-running AI analysis
adds history instead of erasing it.

---

## Engineering highlights

- **One structured call, not N calls per field.** All 8 classification fields are correlated
  reads of the same text, so one batched GPT call (15 items) replaces what could've been 8
  separate calls per item.
- **Closed-set theme taxonomy** — 20 canonical themes + "Other", not free-form generation, so
  dashboard aggregation stays consistent at scale.
- **Two-layer guardrails** — OpenAI's `strict: true` schema, independently re-validated
  against Pydantic. One retry on malformed output, then a safe fallback
  (`category="Other"`, flagged for review) instead of a silent bad write.
- **A real bug caught by testing, not just shipped:** the fuzzy duplicate pre-filter scored
  the project's own test case — *"Unable to login" / "Can't sign in"* — too low to ever reach
  LLM confirmation. Fixed by sending every same-theme pair straight to the LLM, since
  theme-grouping already does the real cost-cutting (`duplicate_service.py`).

## Hybrid ML + LLM Classification

Every category GPT has ever assigned becomes a training example. `train_model.py` trains on
that history, and the resulting model runs *before* GPT — a confident prediction skips GPT
entirely.

**How the gate works** (`ml_classifier_service.classify_with_gate()`):

```
ML confidence >= 0.8 (default)   → use ML category, skip GPT — trusted
ML confidence >= 0.5, below 0.8  → use ML category, skip GPT — flagged "needs review"
ML confidence < 0.5              → call GPT, full classification as before
```

Why two tiers instead of one cutoff: testing showed accuracy doesn't improve cleanly between
0.5 and 0.8 confidence. Rather than guess a single "safe" number, medium-confidence answers
still save the GPT call but are visibly flagged for review (⚠ badge, a "Needs review" filter,
a KPI count) instead of trusted outright.

**Why this works for category, specifically**
- Category is mostly a bag-of-words problem ("crashed", "please add") — TF-IDF captures that
  cheaply, no embeddings needed.
- Logistic Regression is linear (interpretable), trains in milliseconds, and its confidence
  score is exactly what the gate needs.

**Why it doesn't (yet) extend to other fields.** Tried it: training the same recipe on real
sentiment data got 52% accuracy at the same confidence bar that gets category to 83% — barely
better than guessing the majority class. Sentiment, theme, and the rest need more context
than word frequency alone gives you.

**So what fills in the other 6 fields on an ML-handled row?** `heuristic_classifier.py`
estimates them from keyword matches in the text (e.g. "crashed"/"data loss" → Critical
urgency, "slow"/"lag" → Performance & Speed theme) — related to what the feedback actually
says, but still not a trained or GPT judgment. These estimates:
- are excluded from every dashboard chart (`dashboard_service.py` skips ML-sourced rows when
  building sentiment/theme/urgency/severity aggregates)
- show a dashed "est." tag in the feedback table and detail drawer — never presented as
  GPT-equivalent

Every prediction records which model produced it (`prediction_source`) and, for ML rows, its
confidence (`ml_confidence`) — visible on the dashboard's **ML vs GPT** card.

**Advantages**
- One fewer OpenAI call per ML-handled row — direct cost and latency savings.
- Fully interpretable — `coef_` maps straight back to words, unlike a GPT explanation string.
- No new infrastructure — just `scikit-learn` + `joblib`, no vector DB or GPU.

**Limitations**
- Category-only. No trained model ships with the repo — run `train_model.py` manually once
  10+ GPT-classified rows exist, and re-run it periodically as more accumulate.
- Trained on GPT's own outputs, so it inherits GPT's blind spots — it approximates the
  teacher cheaply, it can't exceed it.

## Evaluation

`backend/eval/` ships a 31-item hand-labeled gold set — typos, emoji, sarcasm, code-switched
text, rambling multi-topic feedback, duplicate/contradiction clusters — plus a harness
(`run_eval.py`) that scores the live classifier and writes a timestamped report.

Real before/after from a prompt revision, not a hypothetical:

| Field | v1.0 | v1.1 |
|---|---|---|
| Category | 83.9% | 87.1% |
| Sentiment | 96.8% | 96.8% |
| Theme | 83.9% | 80.6% |
| Urgency | 71.0% | **80.6%** |
| Emotion | 87.1% | 90.3% |

v1.0 under-called urgency on crash/data-loss reports (71%); v1.1 added an explicit decision
rule and a new few-shot example, fixing the gap. The small theme dip is reported as-is — a
31-item set is small enough that some movement is just noise.

---

## Getting started

Full setup (database, backend, frontend, admin promotion, running the eval) is in
**[SETUP.md](SETUP.md)**. Quick version:

```bash
# Database
psql -U postgres -c "CREATE ROLE feedbackiq LOGIN PASSWORD 'feedbackiq';"
psql -U postgres -c "CREATE DATABASE feedbackiq OWNER feedbackiq;"

# Backend
cd backend && python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set DATABASE_URL, OPENAI_API_KEY, JWT_SECRET
alembic upgrade head
uvicorn app.main:app --reload --port 8000

# Frontend
cd frontend && npm install
cp .env.example .env   # VITE_API_BASE_URL=http://localhost:8000/api/v1
npm run dev
```

Register at `/register`, then upload `backend/eval/seed_feedback_dataset.csv` from the
**Upload** page and watch it flow through the dashboard.
`backend/eval/balanced_feedback_dataset.csv` is a second demo set spread evenly across
categories — upload it too if you're heading toward training the ML classifier next.

Once 10+ items are GPT-classified, train the local model so the pipeline starts skipping GPT
on confident predictions:

```bash
cd backend && python train_model.py   # trains + saves models/category_classifier.joblib
```

Re-run it periodically as more GPT-labelled feedback accumulates.

---

## Project layout

```
backend/
  app/
    prompts/          versioned prompt modules (PROMPT_VERSION, few-shots, JSON schemas)
    db/models/         SQLAlchemy models, incl. the versioned ai_predictions schema
    services/           ai_service, ml_classifier_service, heuristic_classifier,
                         pipeline_service, duplicate_service, contradiction_service,
                         dashboard_service, ingestion_service, auth_service
    api/v1/endpoints/    auth, uploads, feedback, dashboard, exports, admin
  train_model.py        trains the local TF-IDF + Logistic Regression category model
  models/                trained model artifacts (category_classifier.joblib), gitignored
  eval/
    eval_dataset.json    31-item hand-labeled gold set
    run_eval.py          evaluation harness
    reports/             timestamped before/after eval reports
    seed_feedback_dataset.csv       135-row realistic demo dataset
    balanced_feedback_dataset.csv   demo set balanced across categories, for the ML gate
frontend/
  src/
    features/            dashboard, upload, feedback, admin — feature-scoped components
    pages/                route-level pages
    api/                  typed API client
```

---

## Roadmap / known limitations

- Contradiction detection is a heuristic (same theme + opposite sentiment) — no LLM
  confirmation layer yet.
- Admin covers approval and delete; role changes and deactivation aren't built yet.
- Exports are CSV only.
- Background jobs run in-process (FastAPI `BackgroundTasks`) — no distributed queue yet.
- Dedup/contradiction detection is scoped per upload batch, not cross-batch or all-time.
- The ML model needs manual retraining (`python train_model.py`) — no schedule yet. The gate
  applies to every ingestion path (CSV/XLSX, paste, single entry, re-run).

## License

[MIT](LICENSE)
