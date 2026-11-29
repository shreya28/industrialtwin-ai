# IndustrialTwin AI — API service

FastAPI service exposing the platform's REST API. See the root `README.md` for full setup.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env          # then edit values
.venv/bin/uvicorn app.main:app --reload --port 8000
```

| Command | Purpose |
|---|---|
| `.venv/bin/pytest` | Tests (no database required) |
| `.venv/bin/ruff check . && .venv/bin/ruff format --check .` | Lint + format |
| `.venv/bin/mypy app` | Strict type check |
| `.venv/bin/alembic revision --autogenerate -m "msg"` | New migration (needs PostgreSQL) |
| `.venv/bin/alembic upgrade head` | Apply migrations |

Layout:

```
app/
  main.py            # app factory, CORS, router mounting
  core/              # settings (env-driven), logging
  db/                # declarative Base, async engine/session
  models/            # SQLAlchemy ORM models (empty — next milestone)
  schemas/           # Pydantic request/response models
  api/v1/routes/     # versioned route modules
migrations/          # Alembic (async)
tests/
```
