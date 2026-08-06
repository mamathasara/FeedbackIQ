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

FeedbackIQ ingests customer feedback — a single note, a pasted batch, or a CSV/XLSX file of
thousands of rows — and runs it through an AI pipeline that classifies **category, sentiment,
emotion, theme, urgency, severity, business impact, and customer intent**. A local ML model,
distilled from GPT's own past classifications, learns to handle the categories it's confident
about on its own — so GPT is only called for the feedback that actually needs it, cutting
LLM cost and latency at scale. Results surface through a SaaS-style analytics dashboard with
duplicate/contradiction detection.

---

## Features

- **Flexible ingestion** — single entry, pasted multi-feedback blob, or CSV/XLSX upload of
  thousands of rows, all going through the same classification pipeline.
- **Rich AI classification** — one structured call per batch tags category, sentiment,
  emotion, theme, urgency, severity, business impact, intent, a confidence score, an
  explanation, and a suggested action.
- **Hybrid ML + LLM classification** — a local TF-IDF + Logistic Regression model, trained by
  knowledge distillation from GPT's own past outputs, handles category for feedback it's
  confident about; GPT is only called for the rest (see
  [Hybrid ML + LLM Classification](#hybrid-ml--llm-classification) below).
- **Live processing pipeline** — an animated 8-stage stepper (reading → cleaning → dedup →
  AI classification → theming → summary → save → dashboard-ready) so users watch large
  uploads progress in real time.
- **Duplicate & contradiction detection** — semantic, theme-aware duplicate grouping and
  same-theme/opposite-sentiment contradiction flags, without paying for embeddings.
- **Analytics dashboard** — KPIs, sentiment/category/emotion breakdowns, top themes, a bug
  leaderboard, feature-request ranking, and an AI-generated "Key Signals" summary.
- **Auth & roles** — cookie-based JWT auth, admin-approval gate on new signups, and a
  role-gated admin panel (usage stats, user approval, delete actions).
- **Prompt evaluation harness** — a hand-labeled gold dataset and scored before/after reports
  for every prompt revision (see [Evaluation](#evaluation) below).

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
    U[User] -->|single / paste / CSV / XLSX| API[FastAPI]
    API -->|sync: parse + persist rows| DB[(PostgreSQL)]
    API -->|schedule| PIPE[Pipeline BackgroundTask]

    subgraph PIPE[8-Stage Pipeline]
        direction TB
        S1[Clean text] --> S2[Remove exact duplicates]
        S2 --> S3[Classify via OpenAI]
        S3 --> S4[Theme-aware dedup + contradictions]
        S4 --> S5[Generate summary]
        S5 --> S6[Refresh dashboard snapshot]
    end

    PIPE --> DB
    DB --> DASH[Dashboard API]
    DASH --> FE[React Frontend]
```

Each feedback row's AI result is stored in a **versioned** `ai_predictions` table (1:N from
`feedback`, never overwritten) — a partial unique index guarantees exactly one active
prediction per row, so re-running AI analysis keeps full history instead of clobbering it.

---

## Engineering highlights

- **One structured call, not N calls per field.** Category, sentiment, emotion, urgency,
  severity, business impact, theme, and intent are all correlated reads of the same text —
  one batched call (15 items) amortizes fixed per-call overhead instead of multiplying it.
- **Closed-set theme taxonomy** (20 canonical themes + "Other"), not free generation, so
  dashboard aggregation stays deterministic at scale.
- **Two-layer guardrails**: OpenAI `strict: true` structured-output schemas, independently
  re-validated against Pydantic models — a single point of failure can't silently corrupt data.
  One retry on malformed output, then a safe fallback (`category="Other"`,
  `needs_human_review=true`) with the raw response logged for review.
- **A real bug caught by testing, not just written and shipped**: the fuzzy duplicate
  pre-filter scored the project's own motivating example — *"Unable to login" / "Can't sign
  in" / "Login failed"* — too low to ever reach LLM confirmation. Fixed by sending every pair
  within a theme bucket straight to the LLM, since theme-grouping already does the real
  cost-cutting (see `duplicate_service.py`).

## Hybrid ML + LLM Classification

Every category GPT has ever assigned is a labelled training example sitting in
`ai_predictions`. `backend/train_model.py` uses that history to train a lightweight
classifier that now runs *ahead of* GPT in the pipeline: confident predictions skip the LLM
call entirely, and only the rows the local model is unsure about still go to GPT.

**Knowledge distillation.** GPT is the **teacher model** — it has no size or latency budget
per call and produces the rich, multi-field classification (category, sentiment, emotion,
theme, urgency, severity, business impact, intent). The local model is the **student
model**: it only learns the one field with the best labels-per-dollar ratio (category), by
training directly on the teacher's past outputs rather than on any hand-labeled set.

**Why TF-IDF.** Customer feedback categorization is largely a bag-of-words problem — "crashed
this app", "please add support for" — for which sparse, word/bigram frequency features are
already a strong signal, are instant to compute, and cost nothing at inference time. There's
no need for contextual embeddings to separate "Bug" from "Feature Request" from "Praise".

**Why Logistic Regression.** It's linear over those TF-IDF features (weights map directly
back to words → interpretable, unlike a GPT judgment), trains in milliseconds even on
thousands of rows, and its `predict_proba` output is exactly the confidence score the
threshold-based fallback needs — a plain `Pipeline([TfidfVectorizer, LogisticRegression])`,
no deep learning.

**Two-tier confidence gate.** For each item, `ml_classifier_service.classify()` scores it
first:

```
ML confidence >= ML_HIGH_CONFIDENCE_THRESHOLD (default 0.8)
    → use the ML category prediction, skip GPT      (prediction_source="ML", needs_human_review=False)
ML confidence >= ML_CONFIDENCE_THRESHOLD (default 0.5), but below the high bar
    → still skip GPT, still prediction_source="ML"  — but needs_human_review=True
else
    → call GPT exactly as before                     (prediction_source="GPT")
```

The second tier exists because calibration on held-out data showed accuracy does *not*
cleanly improve between 0.5 and 0.8 at current data volume (flat around 60-67% per band,
not a clean curve) — moving the single cutoff higher wouldn't have reliably fixed a wrong
answer at, say, 0.51 confidence, since 0.7-0.8 confidence wasn't meaningfully more accurate
either. Rather than pretend a threshold number solves that, medium-confidence ML answers
still save the GPT call but are flagged for review instead of presented with unqualified
trust: a ⚠ badge in the feedback table, a "Needs review only" filter, and a "Needs Review"
count on the dashboard's KPI row (see `FeedbackTable.tsx`, `KpiRow.tsx`).

Every `AIPrediction` row now records which model actually produced it (`prediction_source`)
and, for ML rows, the model's own confidence (`ml_confidence`) — visible on the dashboard's
**ML vs GPT** card (total predictions, split by source, average ML confidence). Duplicate
detection, contradiction detection, and the rest of the pipeline run identically regardless
of which model classified a row.

**Advantages**
- Every ML-handled row is one fewer OpenAI call — directly cuts cost and latency at scale.
- Fully interpretable: `pipeline.named_steps["clf"].coef_` shows exactly which words drove a
  category decision, unlike a GPT explanation string.
- No new infrastructure — `scikit-learn` + `joblib`, no vector DB, no GPU, no separate
  inference service.

**Limitations**
- Category is the only field the trained model predicts. Extending distillation to more
  fields was tried and measured, not assumed: a from-scratch experiment training the same
  TF-IDF + Logistic Regression recipe on ~400 real GPT-labelled sentiment examples got 52%
  accuracy at the same 0.5 confidence bar that gets category to 83% — barely above guessing
  the majority class — so sentiment (and by extension theme/business_impact, which need more
  contextual judgment than sentiment) isn't a good candidate for a second trained model yet.
- Every other field (sentiment, emotion, urgency, severity, business_impact, intent, theme)
  on an ML-sourced row comes from `heuristic_classifier.py` — static keyword matching against
  the feedback text (e.g. "crashed"/"data loss" → Critical urgency, "slow"/"lag" → Performance
  & Speed theme), not a trained or GPT judgment. It exists so an ML row's fields are at least
  related to what the feedback actually says, instead of an identical constant on every row —
  but it makes no accuracy claim and is never treated as verified: `dashboard_service.py`
  still excludes these fields from every aggregate for ML-sourced rows (gated on
  `prediction_source`), and the feedback table / detail drawer mark them with a dashed
  indicator and an "est." tag rather than showing them identically to a GPT-confirmed value.
- No trained model ships with the repo and there's no auto-retrain schedule; run
  `python train_model.py` manually after enough GPT-classified feedback has accumulated
  (10+ samples minimum). Until then every row falls back to GPT, unchanged from before.
- Trained on GPT's own outputs, so it inherits GPT's biases/blind spots on category — it
  cannot exceed the teacher's accuracy, only approximate it cheaply for the easy majority of
  cases.

## Evaluation

`backend/eval/` ships a 31-item hand-labeled gold set covering typos, emoji, sarcasm,
code-switched text, rambling multi-topic feedback, and duplicate/contradiction clusters, plus
a harness (`run_eval.py`) that scores the live classifier and writes a timestamped report.

Real before/after from a prompt revision, not a hypothetical:

| Field | v1.0 | v1.1 |
|---|---|---|
| Category | 83.9% | 87.1% |
| Sentiment | 96.8% | 96.8% |
| Theme | 83.9% | 80.6% |
| Urgency | 71.0% | **80.6%** |
| Emotion | 87.1% | 90.3% |

The v1.0 baseline under-called severity on crash/data-loss reports (71% on urgency); v1.1
added an explicit urgency decision rule and a new few-shot example, fixing the gap. Reported
as-is, including the small theme regression — a 31-item set is small enough that some
movement is noise.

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

Then register at `/register`, upload `backend/eval/seed_feedback_dataset.csv` from the
**Upload** page, and watch it flow through the dashboard. `backend/eval/balanced_feedback_dataset.csv`
is a second demo set with an even spread across categories — upload it too if you're heading
toward training the ML classifier next, since a stratified train/val split needs enough
GPT-labelled examples per category (see `train_model.py`'s `MIN_SAMPLES_FOR_STRATIFY`).

Once enough feedback has been classified by GPT (10+ items), train the local ML classifier
so the pipeline starts skipping GPT on confident predictions:

```bash
cd backend && python train_model.py   # trains + saves models/category_classifier.joblib
```

Re-run it periodically as more GPT-labelled feedback accumulates — see
[Hybrid ML + LLM Classification](#hybrid-ml--llm-classification).

---

## Project layout

```
backend/
  app/
    prompts/          versioned prompt modules (PROMPT_VERSION, few-shots, JSON schemas)
    db/models/         SQLAlchemy models, incl. the versioned ai_predictions schema
    services/           ai_service, ml_classifier_service, pipeline_service, duplicate_service,
                         contradiction_service, dashboard_service, ingestion_service, auth_service
    api/v1/endpoints/    auth, uploads, feedback, dashboard, exports, admin
  train_model.py        trains the local TF-IDF + Logistic Regression category model
  models/                trained model artifacts (category_classifier.joblib), gitignored
  eval/
    eval_dataset.json    31-item hand-labeled gold set
    run_eval.py          evaluation harness
    reports/             timestamped before/after eval reports
    seed_feedback_dataset.csv       135-row realistic demo dataset
    balanced_feedback_dataset.csv   demo set balanced across categories, for building up
                                     enough GPT-labelled data per class before training the ML model
frontend/
  src/
    features/            dashboard, upload, feedback, admin — feature-scoped components
    pages/                route-level pages
    api/                  typed API client
```

---

## Roadmap / known limitations

- Contradiction detection is a zero-LLM heuristic (same theme + opposite sentiment); an
  LLM-confirmation layer is a planned enhancement.
- Admin user management covers approval and delete actions; role changes and deactivation
  are not yet built.
- Exports are CSV only.
- Background jobs run in-process (FastAPI `BackgroundTasks`); a distributed queue
  (Celery/Redis) is the natural upgrade for multi-instance deployment.
- Dedup/contradiction detection is scoped within a single upload batch, not cross-batch/all-time.
- The ML student model must be trained/retrained manually (`python train_model.py`); there's
  no scheduled retraining job yet. The ML gate applies to every ingestion path (CSV/XLSX
  upload, paste, and single-feedback entry, plus re-running an existing item) via the shared
  `ml_classifier_service.classify_with_gate()` helper.

## License

[MIT](LICENSE)
