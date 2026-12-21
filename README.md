# Flowra

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![React](https://img.shields.io/badge/Frontend-React-61DAFB?logo=react&logoColor=white)
![FastAPI](https://img.shields.io/badge/Gateway-FastAPI-009688?logo=fastapi&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

## About

**Flowra** is an interactive, graph-based workspace for branching AI conversations. It lets users explore alternative conversation paths while carrying relevant project constraints into each branch.

## Table of Contents

- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Screenshots](#screenshots)
- [Setup & Installation](#setup--installation)
- [How the App Works](#how-the-app-works)
- [Security & Privacy Notes](#security--privacy-notes)
- [Future Improvements](#future-improvements)
- [License](#license)

## Tech Stack

- **Frontend:** React, Vite, Tailwind CSS, interactive node canvas UI
- **Backend Orchestration:** Python API gateway (FastAPI)
- **Constraint Management:** Decision and Constraint Propagation Graph
- **Database:** PostgreSQL (via `psycopg` 3, with a connection pool)

## Project Structure

```text
Flowra/
├── backend/                 # Backend orchestration and database layer
├── frontend/                # React + Vite client
├── docs/
│   └── images/              # README screenshots
├── .gitignore
└── README.md

```

## Screenshots

### Flowra canvas and branching conversations

![Flowra canvas showing the root conversation and two branches](docs/images/flowra-canvas-overview.png)

### Example: response that follows active constraints

![A login endpoint response that uses parameterized PostgreSQL queries and JSON formatting](docs/images/constraint-success-example.png)

### Example: conflicting request blocked by active constraints

![A request to concatenate user input into raw SQL is rejected](docs/images/constraint-conflict-example.png)

## Setup & Installation

### 1. Create and activate a virtual environment

```bash
python -m venv .venv

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# Windows Command Prompt
.\.venv\Scripts\activate.bat

# macOS / Linux
source .venv/bin/activate

```

### 2. Install dependencies

Run these commands from the project root:

```bash
cd backend
pip install -r requirements.txt

cd ../frontend
npm install

```

### 3. Set up PostgreSQL

Flowra needs a PostgreSQL 12+ database (UTF8 encoding). Locally, for example with Docker:

```bash
docker run --name flowra-pg -e POSTGRES_PASSWORD=change-me -e POSTGRES_DB=flowra -p 5432:5432 -d postgres:16

```

Or create a database on an existing server: `createdb flowra`.

### 4. Configure environment variables

Copy `backend/.env.example` to `backend/.env` and fill in real values:

```env
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DBNAME
GROQ_API_KEY=your_groq_api_key
# GROQ_MODEL=openai/gpt-oss-20b   (optional)
# DB_POOL_MAX=10                  (optional, connections per process)

```

`DATABASE_URL` is a standard libpq connection URI (`postgresql://` or `postgres://`; SQLAlchemy-style `postgresql+psycopg://` is not supported). Most hosted providers require `?sslmode=require`.

Do not commit your real `.env` file or API key. Keep `.env` listed in `.gitignore` (but commit `.env.example`, which holds placeholders only).

### 5. Run the app

Start the backend in one terminal:

```bash
cd backend
uvicorn main:app --reload

```

The schema is created automatically on startup. Start the frontend in a second terminal:

```bash
cd frontend
npm run dev

```

Open the local URL printed by Vite (commonly `http://localhost:5173`).

## How the App Works

1. **Rule Initialization:** The root chat node establishes project parameters, such as the technology stack and storage policies. These are represented as structured constraints.
2. **Fork-Boundary Interception:** When a thread is forked, the gateway processes the conversation context before sending the request to the model.
3. **Active Constraint Propagation:** Relevant rules are passed along graph branches and displayed as badges, with an expandable parent-context summary.
4. **Constraint Enforcement:** The backend includes active constraints with each request and checks for conflicts before forwarding the prompt. A conflicting request can be rejected with an architectural conflict response.
5. **Persistence:** Nodes, edges, constraints, and chat transcripts are stored in PostgreSQL.

## Security & Privacy Notes

* **Server-side constraints:** Keep constraint enforcement on the backend; do not rely only on frontend badges or client-side checks.
* **Persistence:** Conversation data is stored in the PostgreSQL database named by `DATABASE_URL`. Requests are sent to the LLM provider you configure. Use TLS (`sslmode=require`) for remote databases.
* **Secrets handling:** Store `DATABASE_URL` and API keys in `.env` (or your host's environment variables), add `.env` to `.gitignore`, and never commit secrets.

## Future Improvements

* Add Docker and Docker Compose support.
* Implement automated constraint extraction from natural-language messages.
* Add branch merging with constraint reconciliation.

## License

MIT — see the `LICENSE` file.
