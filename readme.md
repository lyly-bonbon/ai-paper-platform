# AI Paper Reading Platform

A FastAPI + React app that crawls Hugging Face Papers, lets you query
the collection, and uses ZhipuAI GLM-4 to recommend papers from
keywords and summarize arXiv PDFs.

## Stack

| Layer | What I used |
| --- | --- |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2 ORM, Pydantic v2, python-jose (JWT) |
| LLM | ZhipuAI `glm-4-flash` via the official `zhipuai` SDK |
| Database | PostgreSQL 15 |
| Crawler / PDFs | `requests` + `parsel` (XPath), `arxiv`, PyMuPDF |
| Frontend | React 18, TypeScript, Material-UI 5 |
| Deploy | Docker + Docker Compose |

## Running it

```bash
cp .env.example .env       # then edit .env
docker-compose up --build
```

- API + Swagger: <http://localhost:5001/docs>
- Frontend: <http://localhost:3000>
- Postgres: `localhost:5432` (`postgres` / `hf_papers_2025`)

`ZHIPUAI_API_KEY` is the only secret you need. If it's blank the app
still starts — `recommend` and `assist/read` just return empty
results. Free key at <https://open.bigmodel.cn/> (phone signup, ~20M
tokens).

### For evaluation

The test suite needs neither Postgres nor a real key — fixtures use
SQLite in-memory and mock the ZhipuAI client:

```bash
cd backend && pip install -r requirements.txt && pytest
# 32 tests, ~1s
```

For full UI verification: `docker-compose up --build`. Drop a
ZhipuAI key into `.env` as `ZHIPUAI_API_KEY=...` to enable AI
features; if it's missing, `/api/recommend` and `/api/assist/read`
return `{}` but everything else still works end-to-end.

---

## Technical implementation

### Layout

```text
backend/
├── app/
│   ├── main.py         # FastAPI entry, CORS, lifespan, router registration
│   ├── database.py     # SQLAlchemy engine, session factory, get_db dependency
│   ├── models.py       # User / Paper / History ORM models
│   ├── auth.py         # /auth/* endpoints, JWT issuance
│   ├── deps.py         # get_current_user — JWT decode + DB lookup
│   ├── routes.py       # /api/* endpoints
│   ├── spider.py       # HuggingFace HTML scraping + arXiv PDF download
│   └── analysis.py     # ZhipuAI calls + prompts
└── tests/              # 32 pytest cases
```

### Data model (`models.py`)

```mermaid
erDiagram
    User ||--o{ History : "owns"
    User {
        int       id            PK
        string    username      UK "indexed"
        string    password_hash
        string    email
    }
    Paper {
        string    id            PK "arXiv ID"
        string    title
        text      authors
        text      abstract
        text      pdf_link
        text      publish_time
        int       year
        int       month
        int       like_num
        string    author_num
        string    github_num
        int       comment_num
        text      img_link
    }
    History {
        int       id            PK
        int       user_id       FK
        string    arxiv_id      "soft-ref to Paper.id"
        string    title
        int       like_num
        string    github_num
        text      img_link
        datetime  access_time
    }
```

Three SQLAlchemy ORM models, all declared with `declarative_base`:

- `User` — passwords hashed with
  `werkzeug.security.generate_password_hash` (no plaintext on disk).
- `Paper` — primary key is the arXiv ID itself, so a Hugging Face row
  and the corresponding arXiv PDF resolve to the same record. No
  surrogate `int` key.
- `History` — `user_id` is a hard FK to `User`. `arxiv_id` is *not* a
  hard FK to `Paper`: the assist-read endpoint can log a paper the
  user found directly on arXiv without it being in our local crawl
  yet. The relationship is denormalized — `title` / `like_num` /
  `github_num` / `img_link` get copied at write time so history rows
  stay readable even if the source row is later deleted.

Tables are created on app startup through FastAPI's `lifespan` hook
(`Base.metadata.create_all`). No Alembic migrations — overkill for
this scope.

### Authentication

`POST /auth/register` hashes the password and inserts a `User` row.
`POST /auth/login` verifies and returns a JWT signed with
`SECRET_KEY` (HS256, 60-minute expiry). The token contains only
`{sub: username, exp: ...}`.

`deps.get_current_user` is a FastAPI dependency: it pulls the bearer
token via `OAuth2PasswordBearer`, decodes it, then loads the `User`
from DB. Routes that need auth take it as `Depends(get_current_user)`
and get a `User` instance for free. Missing or invalid tokens raise
401 before the route body runs.

`/auth/logout` is a no-op endpoint — JWT is stateless, so the client
just drops the token. It exists to keep the frontend happy.

### `POST /api/query` — pure ORM with a column whitelist

The same endpoint serves all the listing pages, so it has to accept
arbitrary `fields` and `where` clauses from the client. The
implementation in `routes.py`:

```python
_PAPER_COLUMNS = {c.key for c in sa_inspect(Paper).columns}

@router.post("/query")
def query_papers(data: QueryRequest, db: Session = Depends(get_db),
                 current_user: User = Depends(get_current_user)):
    fields = [f for f in (data.fields or ["id"]) if f in _PAPER_COLUMNS] or ["id"]
    limit = min(data.limit or 100, 100)
    where = data.where or {}

    for k in where:
        if k not in _PAPER_COLUMNS:
            return err(f"Invalid filter field: {k}", 400)

    columns = [getattr(Paper, f) for f in fields]
    query = db.query(*columns)
    for k, v in where.items():
        query = query.filter(getattr(Paper, k) == v)

    rows = query.limit(limit).all()
    return [dict(zip(fields, row)) for row in rows]
```

The whitelist is computed once at import via `sqlalchemy.inspect()`,
so model changes propagate automatically. Field names from the
request are mapped to column objects with `getattr(Paper, name)` —
SQLAlchemy then builds the SQL and handles parameter binding, which
means there's no f-stringing of user input into queries.

Earlier versions of this endpoint used `text(query_str)` with f-string
concatenation, which was both an assignment-spec violation ("must use
ORM") and an injection bug. The whitelist + ORM rewrite fixes both.

### Crawler (`spider.py`)

`monthly_spider` and `daily_spider` hit
`https://huggingface.co/papers/{month|date}/...`, parse the listing
with `parsel` XPath against the article cards, then follow each link
to grab `authors` / `abstract` / `publish_time` from the detail page.
For each parsed paper the spider does an upsert into the `papers`
table by primary key.

`download_arxiv_pdf` uses the `arxiv` SDK to look up the paper by ID,
then streams the PDF to `./arxiv_pdfs/<id>.pdf`. `extract_text_from_pdf`
opens it with PyMuPDF (`fitz`) and returns the concatenated text of
the first 10 pages, which is what gets fed to the LLM.

Rate-limit handling is the weakest part: HF responds 429 if you hit
it too fast, and the current code passes that HTML body straight to
the parser, which returns an empty list. On the TODO.

### Configuration

All config lives in a single `.env` at the repo root.
`docker-compose.yml` references it as `${VAR}` substitutions:

```yaml
environment:
  - DATABASE_URL=postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@db:5432/${POSTGRES_DB}
  - SECRET_KEY=${SECRET_KEY}
  - ZHIPUAI_API_KEY=${ZHIPUAI_API_KEY}
```

`.env.example` is the committed template; `.env` is gitignored.
`backend/.env` exists only for running the backend outside Docker.
No secrets in code, no secrets in compose.

Full list of variables the code actually reads:

| Variable | Required | Default if unset | Consumed by | Purpose |
| --- | --- | --- | --- | --- |
| `POSTGRES_DB` | yes | — | `db`, `backend` (via `DATABASE_URL`) | DB name |
| `POSTGRES_USER` | yes | — | `db`, `backend` | DB role |
| `POSTGRES_PASSWORD` | yes | — | `db`, `backend` | DB password |
| `DATABASE_URL` | yes in container | `sqlite:///./arxiv.db` | `backend/app/database.py` | Full SQLAlchemy URL; compose builds it from the three vars above |
| `SECRET_KEY` | yes | `super-secret-key-change-in-production` | `auth.py`, `deps.py` | JWT signing key (HS256) |
| `JWT_ALGORITHM` | no | `HS256` | `auth.py`, `deps.py` | JWT algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | no | `60` | `auth.py` | Token TTL in minutes |
| `ZHIPUAI_API_KEY` | optional | empty → AI disabled | `analysis.py` | Enables `/api/recommend` and `/api/assist/read` |
| `CORS_ORIGINS` | no | `http://localhost:3000,http://127.0.0.1:3000` | `main.py` | Comma-separated origin list |
| `PDF_DIR` | no | `./arxiv_pdfs` | `routes.py` | Where downloaded PDFs land |
| `REACT_APP_API_URL` | yes | — | Frontend (CRA) | Backend base URL the frontend hits |

`JWT_SECRET_KEY` appears in `.env.example` and `docker-compose.yml`
for symmetry, but the code currently signs and verifies with
`SECRET_KEY` only. It's there as a placeholder for splitting
session-secret from JWT-secret later.

### Tests

32 pytest cases across three files:

- `test_auth.py` — register / login / logout, including 400/401 paths
- `test_routes.py` — every `/api/*` endpoint, with `@patch` chains for
  the network-touching ones
- `test_analysis.py` — `glm_analysis` and the two business functions,
  covering success, retry-on-bad-JSON, and empty-DB cases

`conftest.py` swaps `app.dependency_overrides[get_db]` to an
in-memory SQLite session, so the whole suite runs in under a second
and doesn't need Postgres or network.

---

## How LLMs are used in this project

There are two unrelated LLM stories here.

### Business integration: ZhipuAI GLM-4-Flash

`analysis.py` exposes two functions, both built on a thin
`glm_analysis(content, system_prompt)` wrapper:

- `content_analysis(text)` — first 10 pages of a PDF →
  `{abstract_summary, research_problem, core_contribution,
  method_name, method_innovation, datasets, experimental_results,
  ablation_study, limitations, conclusion_and_future_work}`. Powers
  `POST /api/assist/read`.
- `keyword_suggest(keywords, db)` — keywords + paper titles from
  Postgres → top-10 papers ranked 0–10. Powers `POST /api/recommend`.

**Prompt structure.** Every prompt has three sections: a role
declaration, a task spec (with numbered field requirements), and a
strict output-format clause that forbids prose or markdown. The model
is told to return either a Python dict or `{}` if it can't fill the
fields.

**Output cleanup.** GLM occasionally wraps its answer in
`` ```python ... ``` ``. The wrapper strips fences before
`json.loads`:

```python
markdown_content = (
    response.choices[0].message.content
    .replace("```python", "")
    .replace("```", "")
    .strip()
)
```

**Retry loop.** LLMs aren't deterministic, so each business function
retries the parse five times:

```python
for _ in range(5):
    try:
        glm_result = json.loads(glm_analysis(content, prompt)["glm_result"].strip())
        return glm_result
    except Exception:
        continue
return {}
```

**Graceful degradation.** `client` is built lazily:

```python
ZHIPUAI_API_KEY = os.getenv("ZHIPUAI_API_KEY", "").strip()
client = ZhipuAI(api_key=ZHIPUAI_API_KEY) if ZHIPUAI_API_KEY else None
```

`glm_analysis` short-circuits to `{}` when `client is None`. Routes
return empty results instead of crashing, so the rest of the app is
usable without a key.

**Why `glm-4-flash`.** It's the cheapest / fastest model in the GLM
family. Paper summarization at this granularity doesn't need a
frontier model, and the free tier gives ~20M tokens which covers
hundreds of demos.

### Development: Cursor + Claude

I used Cursor as the editor with Claude as the model behind it.
Concrete things the agent contributed:

**Tests.** I gave it the route signatures and let it draft
`test_routes.py`, then iterated. The multi-level `@patch` chain for
`assist/read` (mocking `download_arxiv_pdf`, `extract_text_from_pdf`,
and `content_analysis` simultaneously) and the
`app.dependency_overrides[get_db]` fixture in `conftest.py` are
patterns I copied from the agent's output rather than invented myself.

**Docker.** The multi-stage `backend/Dockerfile` (builder with
`build-essential`, runtime without), the `pg_isready` healthcheck
plus `depends_on: { condition: service_healthy }`, and the anonymous
volume fix for the React `node_modules` over bind-mount problem all
came from agent suggestions.

**Two refactors that came out of an audit.** I asked the agent to
check the code against the assignment spec (FastAPI / Postgres / ORM /
Docker / Pytest). It flagged two things:

1. `POST /api/query` was originally written with raw `text(query_str)`
   and f-string concatenation:
   ```python
   query_str = f"SELECT {select_fields} FROM papers"
   conditions = " AND ".join([f"{k}=:{k}" for k in where_clause])
   query_str += f" WHERE {conditions} LIMIT :limit"
   result = db.execute(text(query_str), params).fetchall()
   ```
   That's both an ORM-rule violation and a SQL injection bug, since
   `fields` items and `where` keys went straight into the query. The
   agent proposed the `sqlalchemy.inspect()` whitelist + column
   getattr rewrite that's now in `routes.py`.
2. The ZhipuAI key and DB password were hardcoded in
   `docker-compose.yml`, `backend/.env`, and as an `analysis.py`
   fallback. The agent suggested moving everything to a root `.env`
   with `${VAR}` references in compose, adding `.env.example` as a
   template, gitignoring the real `.env`, and the graceful-degradation
   path for the missing-key case.

**Rules I stuck to.** Nothing got merged without me reading the diff
and `pytest` passing. For non-trivial refactors I asked for the
reasoning first, the diff second. Architecture choices (`glm-4-flash`
over GPT-4o, JWT over server sessions, ORM over raw SQL) stayed with
me.

---

## API

| Method | Endpoint | Auth | Purpose |
| --- | --- | --- | --- |
| POST | `/auth/register` | — | Create account |
| POST | `/auth/login` | — | Get JWT |
| POST | `/auth/logout` | — | No-op; JWT is stateless |
| POST | `/api/collect/monthly` | JWT | Crawl one month of HF Papers |
| POST | `/api/collect/daily` | JWT | Crawl one day |
| POST | `/api/query` | JWT | Filter papers (whitelist-validated) |
| POST | `/api/recommend` | JWT | Keyword → top-10 ranked papers |
| POST | `/api/assist/read` | JWT | arXiv ID → PDF + AI summary |
| GET | `/api/history` | JWT | Last 50 read entries |
| GET | `/api/pdf/{filename}` | — | Serves the downloaded PDF for `<iframe>` |
| GET | `/health` | — | Liveness probe |

Error responses across all endpoints share one shape so the frontend
can read them uniformly:

```json
{"error": "<message>"}
```

(`/auth/*` 401s use `{"detail": "..."}` instead because they're
raised by FastAPI's built-in auth middleware before our handler
runs.)

### Examples

```http
POST /auth/register
{"username": "alice", "password": "hunter2", "email": "a@b.com"}

201  {"message": "Registration successful"}
400  {"error": "Username already exists"}
```

```http
POST /auth/login
{"username": "alice", "password": "hunter2"}

200  {"access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...", "token_type": "bearer"}
401  {"error": "Login failed"}
```

```http
POST /auth/logout

200  {"message": "Logout successful"}
```

```http
POST /api/collect/daily          Authorization: Bearer <jwt>
{"year": 2025, "month": 1, "day": 15}

200  {
       "info": "Success",
       "result": [
         {"id": "2501.04519", "title": "rStar-Math: ...",
          "like_num": 189, "github_num": "850", "comment_num": 24,
          "authors": "Microsoft Research", "abstract": "...",
          "publish_time": "Published 2025-01-08",
          "img_link": "https://huggingface.co/...",
          "link": "https://huggingface.co/papers/2501.04519",
          "author_num": "8"}
       ]
     }
```

`/api/collect/monthly` has the same shape, with a `{year, month}` body.

```http
POST /api/query                  Authorization: Bearer <jwt>
{"fields": ["id", "title", "like_num"], "where": {"year": 2025}, "limit": 5}

200  [
       {"id": "2501.12948", "title": "DeepSeek-R1: Incentivizing Reasoning...", "like_num": 312},
       {"id": "2501.04519", "title": "rStar-Math: ...",                       "like_num": 189}
     ]
400  {"error": "Invalid filter field: foo"}
401  {"detail": "Not authenticated"}
```

```http
POST /api/recommend              Authorization: Bearer <jwt>
{"keywords": "large language model reasoning"}

200  [
       {"arxiv_id": "2501.12948", "title": "DeepSeek-R1: ...",
        "suggest_score": 9,
        "img_link": "...", "like_num": 312, "github_num": "2.5k",
        "publish_time": "Published 2025-01-22"},
       ...
     ]

(When ZHIPUAI_API_KEY is unset the endpoint returns `{}` instead of a list.)
```

```http
POST /api/assist/read            Authorization: Bearer <jwt>
{"arxiv_id": "2310.06825"}

200  {
       "pdf_url": "https://arxiv.org/pdf/2310.06825v1",
       "analysis": {
         "abstract_summary":     "Mistral 7B is a 7B-parameter LM...",
         "research_problem":     "Trade-off between model size and performance",
         "core_contribution":    "Mistral 7B; GQA + SWA; outperforms Llama-2 13B",
         "method_name":          "Mistral 7B",
         "method_innovation":    "Grouped-Query Attention; Sliding Window Attention",
         "datasets":             "MMLU; HellaSwag; PIQA; ARC; ...",
         "experimental_results": "MMLU 60.1; Code HumanEval 30.5; ...",
         "ablation_study":       "",
         "limitations":          "",
         "conclusion_and_future_work": "Mistral 7B sets a new..."
       },
       "download_info": {
         "arxiv_id": "2310.06825",
         "pdf_path": "/app/backend/arxiv_pdfs/2310.06825.pdf",
         "title": "Mistral 7B",
         "authors": ["Albert Q. Jiang", "..."],
         "pdf_url": "https://arxiv.org/pdf/2310.06825v1",
         "published": "2023-10-10"
       }
     }
400  {"error": "arXiv ID 9999.99999 not found or invalid"}
```

```http
GET /api/history                 Authorization: Bearer <jwt>

200  [
       {"id": 17, "arxiv_id": "2310.06825", "title": "Mistral 7B",
        "like_num": 178, "github_num": "3.2k",
        "img_link": "https://...",
        "access_time": "2025-01-15 10:30:42"}
     ]
```

```http
GET /api/pdf/2310.06825.pdf

200  Content-Type: application/pdf  (~3.7 MB binary)
404  {"error": "File not found"}
```

```http
GET /health

200  {"status": "ok"}
```

## Known issues

- HF crawler has no 429 handling; if you trigger collect too often
  the parser silently returns 0 papers. Wait ~30s between calls.
- React 19 + MUI 7 needs `--legacy-peer-deps` to install (the
  Dockerfile already passes this).
- PDF preview uses a plain `<iframe>` because `react-pdf` was throwing
  rendering errors in some browsers. No in-page text selection.
