# Authentication and conversations

Supabase Auth manages Flowra's email/password identities. Conversation graphs remain in the PostgreSQL database configured by `DATABASE_URL`; Supabase Auth does not replace that database.

## Supabase setup

1. Enable the Email provider in **Authentication → Sign In / Providers**. Leave Google and GitHub disabled.
2. In **Authentication → URL Configuration**, add `http://localhost:5173/**` to the allowed redirect URLs. Add the exact production frontend URL before deployment.
3. Run [`../supabase/gmail_signup_hook.sql`](../supabase/gmail_signup_hook.sql) in the Supabase SQL Editor. In **Authentication → Hooks → Before User Created**, enable `public.flowra_gmail_signup_guard`. This hook enforces Gmail-only registration server-side; the frontend check is only for usability.
4. Configure an asymmetric JWT signing key supported by the verifier (ES256, RS256, or EdDSA). FastAPI validates tokens using the public JWKS endpoint; no JWT signing secret is needed by this application.
5. In **Project Settings → API**, copy the Project URL and publishable key. Never expose the service-role key.

Email confirmation may be disabled during local setup. Enable it and configure reliable email delivery before production.

## Environment

Copy `frontend/.env.example` to `frontend/.env` and set `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`. Leave `VITE_API_URL` empty for local development; Vite proxies `/api` to `http://localhost:8000`.
For deployment, set `VITE_API_URL` to the backend origin and set `FRONTEND_ORIGINS` to the exact deployed frontend origin.

In `backend/.env`, retain the existing `DATABASE_URL`, `GROQ_API_KEY`, and `GROQ_MODEL`, then set:

- `SUPABASE_URL` to the project URL.
- `SUPABASE_JWT_AUDIENCE=authenticated`.
- `FRONTEND_ORIGINS` to a comma-separated list of exact frontend origins.
- `LEGACY_OWNER_USER_ID` if the PostgreSQL database already has threads.

## Existing data migration

The additive schema migration creates one conversation per existing root thread, assigns all descendant branches to that conversation, and preserves messages and constraint edges. Existing trees are assigned to `LEGACY_OWNER_USER_ID`; the migration fails and rolls back if existing data is present and the owner ID is missing or invalid.

To migrate an existing database, create the designated Gmail Auth user in Supabase first (or use an existing Gmail account), copy its UUID from **Authentication → Users**, set `LEGACY_OWNER_USER_ID`, and only then start the updated backend. Empty databases do not need this setting.

## Run locally

```powershell
# Backend
Set-Location backend
python -m venv .venv
..\.venv\Scripts\python.exe -m pip install -r requirements.txt
..\.venv\Scripts\python.exe -m uvicorn main:app --reload

# Frontend, in another terminal from the repository root
Set-Location frontend
npm install
npm run dev
```

Set `TEST_DATABASE_URL` to a disposable PostgreSQL database before running database tests. Never use a production database for tests.

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pip install pytest httpx
..\.venv\Scripts\python.exe -m pytest
```
