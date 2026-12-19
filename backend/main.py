import json
import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import openai
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

import auth
import db

load_dotenv(override=True)  # backend/.env
log = logging.getLogger("forkcanvas")

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
# The SDK raises at construction if the key is None, so use a placeholder and check in llm().
client = openai.OpenAI(
    api_key=GROQ_API_KEY or "unset", base_url="https://api.groq.com/openai/v1", max_retries=2
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]

REJECT_TAG = "[⚠️ AUDIT REJECTION:"  # the frontend matches this exact prefix

CHAT_FORMAT_PROMPT = (
    "Your messages are conversational replies to the user, not HTTP responses from the application "
    "they may be building. Requirements for the application's HTTP response bodies apply only to "
    "those API responses, not to your chat replies. Unless the user explicitly requests JSON for "
    "your reply, explain and refuse in plain prose, not JSON or a JSON code block. When refusing "
    "because a request conflicts with a security requirement or active constraint, name the "
    "conflicting request and rule, briefly explain why, and offer a compliant alternative; do not "
    "respond with only a generic apology or refusal."
)

COMPRESS_PROMPT = """You distill a conversation so a forked branch can continue without the full transcript.
Reply with a JSON object only:
{"constraints": {"language": string|null, "database": string|null, "style_rules": [string]}, "summary": string}
- constraints: architectural decisions the conversation has committed to. Use null / [] when undecided.
- summary: facts, decisions and open questions needed to continue, at most 150 words."""

# Fenced-code tags that count as a programming language, normalised through ALIASES.
LANGS = {
    "python", "javascript", "typescript", "go", "java", "rust",
    "ruby", "php", "csharp", "cpp", "c", "kotlin", "swift", "scala",
    "react", "jsx", "tsx", "html", "css"
}

ALIASES = {
    "py": "python",
    "js": "javascript",
    "jsx": "javascript",
    "node": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "golang": "go",
    "rs": "rust",
    "rb": "ruby",
    "c#": "csharp",
    "cs": "csharp",
    "c++": "cpp",
    "react": "javascript",  # Maps React constraints to JavaScript/JSX fenced blocks
}
FENCE = re.compile(r"^\s*```\s*([\w+#-]+)", re.M)


@asynccontextmanager
async def lifespan(app):
    db.init()
    try:
        yield
    finally:
        db.close()


app = FastAPI(lifespan=lifespan)

DEFAULT_ORIGINS = [
    "https://flowra-jade.vercel.app",
    "https://flowra-git-main-manju-9fac.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
allowed_origins = [
    origin.strip()
    for origin in os.getenv("FRONTEND_ORIGINS", ",".join(DEFAULT_ORIGINS)).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(db.OperationalError)
def database_unavailable(request: Request, exc: db.OperationalError):
    """Connection failures and pool timeouts -> 503 instead of an unhandled 500."""
    log.error("database unavailable: %s", exc)
    return JSONResponse({"detail": "database unavailable"}, status_code=503)


@app.get("/")
def health():
    return {"status": "ok", "service": "flowra-api"}


class NewThread(BaseModel):
    id: str | None = None
    parent_id: str | None = None
    content: Text | None = None


class NewMessage(BaseModel):
    content: Text


class ConversationTitle(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ArchitecturalConstraints(BaseModel):
    language: str | None = None
    database: str | None = None
    style_rules: list[str] = Field(default_factory=list)


class Override(ArchitecturalConstraints):
    model_config = ConfigDict(extra="forbid")  # API accepts only the supported fields


def graph(conversation_id, user_id):
    threads = db.all_threads(conversation_id, user_id)
    return {
        "conversation_id": conversation_id,
        "nodes": [
            {
                "id": t["id"],
                "type": "chatThread",
                "position": {"x": 0, "y": 0},
                "data": {
                    "title": t["title"],
                    "parent_id": t["parent_id"],
                    "messages": t["messages"],
                    **(t["edge"] or {}),  # inherited_constraints, overrides, effective_constraints, summary
                },
            }
            for t in threads
        ],
        "edges": [
            {"id": f'{t["parent_id"]}-{t["id"]}', "source": t["parent_id"], "target": t["id"]}
            for t in threads
            if t["parent_id"]
        ],
    }


def llm(messages, **kwargs):
    """One raw LLM call. Raises 503/502 instead of returning anything unusable."""
    if not GROQ_API_KEY:
        raise HTTPException(503, "GROQ_API_KEY is not configured")
    try:
        resp = client.chat.completions.create(model=MODEL, messages=messages, max_completion_tokens=2048, **kwargs)
    except openai.OpenAIError as e:  # connection, status and timeout errors
        log.exception("Groq call failed")
        raise HTTPException(502, f"LLM error: {e}")
    text = (resp.choices[0].message.content or "").strip()
    if not text:  # reasoning models can spend the whole token budget thinking
        raise HTTPException(502, "LLM returned an empty reply")
    return text


def context(thread_id, conversation_id, user_id):
    """(history, edge) for a thread. Forks see only their own turns; the parent arrives compressed via edge."""
    edge = db.get_edge(thread_id, conversation_id, user_id)
    if not edge:
        return db.get_thread_ancestry(thread_id, conversation_id, user_id), None
    return [
        {"role": m["role"], "content": m["content"]}
        for m in db.get_thread_messages(thread_id, conversation_id, user_id)
    ], edge


def compress(parent_id, conversation_id, user_id):
    """Fork-time: summarise the parent's context and extract its constraints. The parent's EFFECTIVE
    constraints (inherited + overrides) are inherited as-is; extraction only fills unset fields."""
    history, edge = context(parent_id, conversation_id, user_id)
    inherited = edge["effective_constraints"] if edge else {}
    payload = {"active_constraints": inherited, "prior_summary": edge["summary"] if edge else "", "conversation": history}
    raw = llm(
        [{"role": "system", "content": COMPRESS_PROMPT}, {"role": "user", "content": json.dumps(payload)}],
        response_format={"type": "json_object"},
    )
    try:
        out = json.loads(raw)
        found = ArchitecturalConstraints.model_validate(out.get("constraints") or {}).model_dump(exclude_defaults=True)
    except (ValueError, AttributeError) as e:  # bad JSON, non-object JSON, or pydantic ValidationError
        raise HTTPException(502, f"constraint extraction failed: {e}")
    constraints = ArchitecturalConstraints(**{**found, **{k: v for k, v in inherited.items() if v}}).model_dump()
    return {"effective_constraints": constraints, "summary": str(out.get("summary") or "")}


def inherit(edge):
    """The protected system block a fork's LLM calls start with, built from the effective constraints."""
    rules = "\n".join(
        f"- {k}: {'; '.join(v) if isinstance(v, list) else 'MUST be ' + v}"
        for k, v in edge["effective_constraints"].items() if v
    )
    return (
        f"{CHAT_FORMAT_PROMPT}\n\n"
        f"BINDING ARCHITECTURAL CONSTRAINTS:\n{rules or '- none'}\n\n"
        "If a request conflicts with these constraints, do not provide the conflicting instructions. "
        "Explain the specific conflict in plain language and offer a safe alternative.\n\n"
        f"Compressed parent context:\n{edge['summary'] or '(empty)'}"
    )


def canonical(name):
    name = name.strip().lower()
    return ALIASES.get(name, name)


def reject(text, reason):
    log.warning("audit rejection: %s", reason)
    return f"{REJECT_TAG} {reason}]\n\n{text}"


def validate(text, constraints):
    if not constraints.get("language"):
        return text

    # Extract all valid canonical language tags mentioned in the constraint string
    tokens = re.split(r"[\s/,(]+", constraints["language"].strip())
    allowed = {canonical(tok) for tok in tokens if canonical(tok) in LANGS}

    if not allowed:
        return text

    # Check for any fenced code block language that isn't in the allowed set
    found = {canonical(lang) for lang in FENCE.findall(text)}
    bad = sorted({lang for lang in found if lang in LANGS and lang not in allowed})

    if bad:
        allowed_str = ", ".join(sorted(allowed))
        return reject(
            text,
            f"language must be one of [{allowed_str}], reply contains {', '.join(bad)}"
        )

    return text


def complete(history, edge=None):
    """One LLM turn; forks get the effective constraints injected first and the reply validated."""
    system_prompt = inherit(edge) if edge else CHAT_FORMAT_PROMPT
    constraints = edge["effective_constraints"] if edge else {}
    return validate(
        llm([{"role": "system", "content": system_prompt}] + history),
        constraints,
    )


def constraint_state(thread_id, edge):
    if not edge:
        raise HTTPException(404, "thread has no parent edge")
    return {"thread_id": thread_id, **edge}


# Plain `def` routes: FastAPI runs them in a threadpool, so blocking SDK and database calls
# do not stall the event loop.


def require_conversation(conversation_id, user):
    conversation = db.get_conversation(conversation_id, user.id)
    if not conversation:
        raise HTTPException(404, "conversation not found")
    return conversation


def create_thread_for_user(conversation_id, body, user):
    require_conversation(conversation_id, user)
    if body.parent_id and not db.thread_exists(body.parent_id, conversation_id, user.id):
        raise HTTPException(404, "parent thread not found")

    thread_id = body.id or uuid.uuid4().hex
    edge = compress(body.parent_id, conversation_id, user.id) if body.parent_id else None
    msgs = []
    if body.content:
        reply = complete([{"role": "user", "content": body.content}], edge)
        msgs = [("user", body.content), ("assistant", reply)]

    try:
        db.create_thread(
            thread_id,
            body.parent_id,
            msgs,
            edge,
            conversation_id=conversation_id,
            user_id=user.id,
        )
    except db.IntegrityError:
        raise HTTPException(409, "thread id already exists or parent is invalid")

    return {
        "thread_id": thread_id,
        "messages": db.get_thread_messages(thread_id, conversation_id, user.id),
        **graph(conversation_id, user.id),
    }


def append_to_thread(conversation_id, thread_id, content, user):
    if not db.thread_exists(thread_id, conversation_id, user.id):
        raise HTTPException(404, "thread not found")
    history, edge = context(thread_id, conversation_id, user.id)
    reply = complete(history + [{"role": "user", "content": content}], edge)
    if not db.add_messages(
        thread_id,
        conversation_id,
        user.id,
        [("user", content), ("assistant", reply)],
    ):
        raise HTTPException(404, "thread not found")
    return {
        "thread_id": thread_id,
        "messages": db.get_thread_messages(thread_id, conversation_id, user.id),
        **graph(conversation_id, user.id),
    }


@app.get("/api/auth/me")
def auth_me(user: auth.User = Depends(auth.current_user)):
    return {"id": user.id, "email": user.email}


@app.post("/api/conversations", status_code=201)
def create_conversation(user: auth.User = Depends(auth.current_user)):
    return db.create_conversation(user.id)


@app.get("/api/conversations")
def list_conversations(user: auth.User = Depends(auth.current_user)):
    return {"conversations": db.list_conversations(user.id)}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str, user: auth.User = Depends(auth.current_user)):
    conversation = require_conversation(conversation_id, user)
    return {"conversation": conversation, **graph(conversation_id, user.id)}


@app.patch("/api/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: str,
    body: ConversationTitle,
    user: auth.User = Depends(auth.current_user),
):
    conversation = db.rename_conversation(conversation_id, user.id, body.title)
    if not conversation:
        raise HTTPException(404, "conversation not found")
    return {"conversation": conversation}


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, user: auth.User = Depends(auth.current_user)):
    if not db.delete_conversation(conversation_id, user.id):
        raise HTTPException(404, "conversation not found")
    return {"deleted": True}


@app.get("/api/conversations/{conversation_id}/messages")
def get_conversation_messages(conversation_id: str, user: auth.User = Depends(auth.current_user)):
    require_conversation(conversation_id, user)
    threads = db.all_threads(conversation_id, user.id)
    return {
        "messages": [
            {"thread_id": thread["id"], **message}
            for thread in threads
            for message in thread["messages"]
        ]
    }


@app.post("/api/conversations/{conversation_id}/messages", status_code=201)
def post_conversation_message(
    conversation_id: str,
    body: NewMessage,
    user: auth.User = Depends(auth.current_user),
):
    return create_thread_for_user(
        conversation_id,
        NewThread(content=body.content),
        user,
    )


@app.post("/api/conversations/{conversation_id}/threads", status_code=201)
def create_thread(
    conversation_id: str,
    body: NewThread,
    user: auth.User = Depends(auth.current_user),
):
    return create_thread_for_user(conversation_id, body, user)


@app.get("/api/conversations/{conversation_id}/threads/{thread_id}/messages")
def get_thread_messages(
    conversation_id: str,
    thread_id: str,
    user: auth.User = Depends(auth.current_user),
):
    if not db.thread_exists(thread_id, conversation_id, user.id):
        raise HTTPException(404, "thread not found")
    return {
        "thread_id": thread_id,
        "messages": db.get_thread_messages(thread_id, conversation_id, user.id),
    }


@app.post("/api/conversations/{conversation_id}/threads/{thread_id}/messages", status_code=201)
def post_message(
    conversation_id: str,
    thread_id: str,
    body: NewMessage,
    user: auth.User = Depends(auth.current_user),
):
    return append_to_thread(conversation_id, thread_id, body.content, user)


@app.delete("/api/conversations/{conversation_id}/threads/{thread_id}")
def delete_thread(
    conversation_id: str,
    thread_id: str,
    user: auth.User = Depends(auth.current_user),
):
    if not db.delete_thread(thread_id, conversation_id, user.id):
        raise HTTPException(404, "thread not found")
    return graph(conversation_id, user.id)


@app.put("/api/conversations/{conversation_id}/threads/{thread_id}/constraints")
def override(
    conversation_id: str,
    thread_id: str,
    body: Override,
    user: auth.User = Depends(auth.current_user),
):
    patch = body.model_dump(exclude_unset=True)
    if not patch or None in patch.values():
        raise HTTPException(422, "send at least one non-null supported field")
    edge = db.set_override(thread_id, conversation_id, user.id, patch)
    if edge is None:
        if not db.thread_exists(thread_id, conversation_id, user.id):
            raise HTTPException(404, "thread not found")
        raise HTTPException(404, "thread has no parent edge")
    return constraint_state(thread_id, edge)


@app.delete("/api/conversations/{conversation_id}/threads/{thread_id}/constraints/{field}")
def revoke(
    conversation_id: str,
    thread_id: str,
    field: Literal["language", "database", "style_rules"],
    user: auth.User = Depends(auth.current_user),
):
    edge = db.revoke_override(thread_id, conversation_id, user.id, field)
    if edge is None:
        if not db.thread_exists(thread_id, conversation_id, user.id):
            raise HTTPException(404, "thread not found")
        raise HTTPException(404, "thread has no parent edge")
    return constraint_state(thread_id, edge)