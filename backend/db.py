import os
import threading
import uuid
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

# Re-exported so callers (main.py) don't need to import the driver.
IntegrityError = psycopg.IntegrityError
OperationalError = psycopg.OperationalError  # also covers psycopg_pool.PoolTimeout

POOL_MAX = int(os.environ.get("DB_POOL_MAX", "10"))
MIGRATION_LOCK = 727_001  # arbitrary pg_advisory_xact_lock key: serialises concurrent init() calls

# Schema versions are recorded in `schema_migrations` (PostgreSQL has no PRAGMA user_version).
# `seq` replaces SQLite's implicit rowid: an explicit, monotonically increasing insertion order
# used for every ORDER BY below. Timestamps are UTC, and are formatted as 'YYYY-MM-DD HH:MM:SS'
# on read so the API output is identical to the SQLite version.
SCHEMA_V1 = """
CREATE TABLE threads (
    seq        BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    id         TEXT PRIMARY KEY,
    parent_id  TEXT REFERENCES threads(id),
    title      TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);
CREATE TABLE messages (
    seq        BIGINT GENERATED ALWAYS AS IDENTITY UNIQUE,
    id         TEXT PRIMARY KEY,
    thread_id  TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content    TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);
CREATE INDEX idx_threads_parent  ON threads(parent_id);
CREATE INDEX idx_messages_thread ON messages(thread_id, seq);
"""

# One row per forked thread: `constraints` = INHERITED constraints (parent's effective set at fork
# time, JSONB) and the compressed parent context that replaces the full ancestry in its LLM calls.
SCHEMA_V2 = """
CREATE TABLE edge_constraints (
    child_id    TEXT PRIMARY KEY REFERENCES threads(id) ON DELETE CASCADE,
    parent_id   TEXT NOT NULL REFERENCES threads(id),
    constraints JSONB NOT NULL,
    summary     TEXT NOT NULL DEFAULT ''
);
"""

# Local overrides (JSONB object). Existing rows start with none.
SCHEMA_V3 = "ALTER TABLE edge_constraints ADD COLUMN overrides JSONB NOT NULL DEFAULT '{}';"

def _migrate_v4(c):
    """Create conversation ownership and assign existing thread trees to one account."""
    c.execute("""
        CREATE TABLE conversations (
            id         TEXT PRIMARY KEY,
            user_id    TEXT NOT NULL,
            title      TEXT NOT NULL DEFAULT 'New conversation',
            title_locked BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
            updated_at TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc'),
            UNIQUE (id, user_id)
        )
    """)
    c.execute("ALTER TABLE threads ADD COLUMN conversation_id TEXT")
    c.execute("ALTER TABLE threads ADD COLUMN user_id TEXT")

    has_threads = c.execute("SELECT EXISTS (SELECT 1 FROM threads) AS has_threads").fetchone()["has_threads"]
    if has_threads:
        owner_id = os.environ.get("LEGACY_OWNER_USER_ID", "").strip()
        if not owner_id:
            raise RuntimeError(
                "LEGACY_OWNER_USER_ID is required to migrate existing threads. "
                "Set it to the designated Supabase user's UUID and restart."
            )
        try:
            owner_id = str(uuid.UUID(owner_id))
        except ValueError as exc:
            raise RuntimeError("LEGACY_OWNER_USER_ID must be a valid Supabase user UUID") from exc

        c.execute(
            "INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
            "SELECT id, %s, COALESCE(NULLIF(title, ''), 'Imported conversation'), created_at, created_at "
            "FROM threads WHERE parent_id IS NULL",
            (owner_id,),
        )
        c.execute("""
            WITH RECURSIVE tree(id, root_id) AS (
                SELECT id, id FROM threads WHERE parent_id IS NULL
                UNION ALL
                SELECT child.id, tree.root_id
                FROM threads child JOIN tree ON child.parent_id = tree.id
            )
            UPDATE threads t
            SET conversation_id = tree.root_id, user_id = %s
            FROM tree
            WHERE t.id = tree.id
        """, (owner_id,))
        unassigned = c.execute(
            "SELECT count(*) AS n FROM threads WHERE conversation_id IS NULL"
        ).fetchone()["n"]
        if unassigned:
            raise RuntimeError(
                f"Cannot migrate {unassigned} thread(s) that are not reachable from a root thread."
            )

    c.execute("ALTER TABLE threads ALTER COLUMN conversation_id SET NOT NULL")
    c.execute("ALTER TABLE threads ALTER COLUMN user_id SET NOT NULL")
    c.execute("ALTER TABLE threads ADD CONSTRAINT uq_threads_id_conversation UNIQUE (id, conversation_id)")
    c.execute(
        "ALTER TABLE threads ADD CONSTRAINT fk_threads_conversation_owner "
        "FOREIGN KEY (conversation_id, user_id) REFERENCES conversations(id, user_id) ON DELETE CASCADE"
    )
    c.execute(
        "ALTER TABLE threads ADD CONSTRAINT fk_threads_parent_conversation "
        "FOREIGN KEY (parent_id, conversation_id) REFERENCES threads(id, conversation_id)"
    )
    c.execute("CREATE INDEX idx_conversations_user_updated ON conversations(user_id, updated_at DESC)")
    c.execute("CREATE INDEX idx_threads_conversation ON threads(conversation_id, seq)")


MIGRATIONS = [(1, SCHEMA_V1), (2, SCHEMA_V2), (3, SCHEMA_V3), (4, _migrate_v4)]

TS = "to_char({0}, 'YYYY-MM-DD HH24:MI:SS')"

# Target thread up to the root (depth 0 = target), then messages oldest-ancestor-first.
# seq is insertion order, so it breaks created_at ties (1-second resolution).
ANCESTRY_SQL = """
WITH RECURSIVE chain(id, parent_id, depth) AS (
    SELECT id, parent_id, 0
    FROM threads
    WHERE id = %s AND conversation_id = %s AND user_id = %s
    UNION ALL
    SELECT t.id, t.parent_id, chain.depth + 1
    FROM threads t JOIN chain ON t.id = chain.parent_id
    WHERE t.conversation_id = %s AND t.user_id = %s
)
SELECT m.role, m.content
FROM chain JOIN messages m ON m.thread_id = chain.id
ORDER BY chain.depth DESC, m.seq
"""

_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    """Lazily open the connection pool. DATABASE_URL is read here, not at import, because
    main.py calls load_dotenv() after importing this module."""
    global _pool
    with _pool_lock:
        if _pool is None:
            url = os.environ.get("DATABASE_URL")
            if not url:
                raise RuntimeError("DATABASE_URL is not set (e.g. postgresql://user:password@host:5432/dbname)")
            pool = ConnectionPool(
                url,
                min_size=1,
                max_size=POOL_MAX,
                kwargs={
                    "row_factory": dict_row,
                    "prepare_threshold": None,  # None: safe behind PgBouncer
                    "client_encoding": "UTF8",  # never return bytes, even from a SQL_ASCII database
                },
                check=ConnectionPool.check_connection,  # drop connections a proxy/server closed while idle
                open=False,
            )
            pool.open(wait=True, timeout=15)
            _pool = pool
        return _pool


def close():
    """Close the pool (app shutdown, tests)."""
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool:
        pool.close()


@contextmanager
def db():
    # Pool connection context: commit on success, rollback on error, then returned to the pool.
    with _get_pool().connection() as conn:
        yield conn


def init():
    """Bring the database to the latest schema. Safe to call on every startup, and from several
    workers at once: all steps run in one transaction behind an advisory lock (PostgreSQL DDL is
    transactional, so a failure leaves nothing half-applied)."""
    with db() as c:
        c.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
        c.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY,"
            " applied_at TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc'))"
        )
        applied = {r["version"] for r in c.execute("SELECT version FROM schema_migrations")}
        for version, migration in MIGRATIONS:
            if version not in applied:
                if callable(migration):
                    migration(c)
                else:
                    c.execute(migration)
                c.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))


def _edge(r):
    """The ONLY place effective constraints are computed: overrides win over inherited."""
    inherited, overrides = r["constraints"], r["overrides"]  # JSONB arrives as dicts
    return {
        "inherited_constraints": inherited,
        "overrides": overrides,
        "effective_constraints": {**inherited, **overrides},
        "summary": r["summary"],
    }


def create_conversation(user_id, conversation_id=None):
    conversation_id = conversation_id or uuid.uuid4().hex
    with db() as c:
        return c.execute(
            "INSERT INTO conversations (id, user_id) VALUES (%s, %s) "
            "RETURNING id, title, "
            f"{TS.format('created_at')} AS created_at, {TS.format('updated_at')} AS updated_at",
            (conversation_id, user_id),
        ).fetchone()


def list_conversations(user_id):
    with db() as c:
        return c.execute(
            f"SELECT id, title, {TS.format('created_at')} AS created_at, "
            f"{TS.format('updated_at')} AS updated_at FROM conversations "
            "WHERE user_id = %s ORDER BY updated_at DESC, id",
            (user_id,),
        ).fetchall()


def get_conversation(conversation_id, user_id):
    with db() as c:
        return c.execute(
            f"SELECT id, title, {TS.format('created_at')} AS created_at, "
            f"{TS.format('updated_at')} AS updated_at FROM conversations "
            "WHERE id = %s AND user_id = %s",
            (conversation_id, user_id),
        ).fetchone()


def rename_conversation(conversation_id, user_id, title):
    with db() as c:
        return c.execute(
            "UPDATE conversations SET title = %s, title_locked = TRUE, updated_at = (now() AT TIME ZONE 'utc') "
            "WHERE id = %s AND user_id = %s "
            f"RETURNING id, title, {TS.format('created_at')} AS created_at, {TS.format('updated_at')} AS updated_at",
            (title, conversation_id, user_id),
        ).fetchone()


def delete_conversation(conversation_id, user_id):
    with db() as c:
        if not c.execute(
            "SELECT 1 FROM conversations WHERE id = %s AND user_id = %s FOR UPDATE",
            (conversation_id, user_id),
        ).fetchone():
            return False
        c.execute(
            "DELETE FROM edge_constraints e USING threads t "
            "WHERE e.child_id = t.id AND t.conversation_id = %s AND t.user_id = %s",
            (conversation_id, user_id),
        )
        return c.execute(
            "DELETE FROM conversations WHERE id = %s AND user_id = %s",
            (conversation_id, user_id),
        ).rowcount > 0


def thread_exists(thread_id, conversation_id, user_id):
    with db() as c:
        return c.execute(
            "SELECT 1 FROM threads WHERE id = %s AND conversation_id = %s AND user_id = %s",
            (thread_id, conversation_id, user_id),
        ).fetchone() is not None


def _append(c, thread_id, conversation_id, user_id, msgs):
    if not c.execute(
        "SELECT 1 FROM threads WHERE id = %s AND conversation_id = %s AND user_id = %s FOR UPDATE",
        (thread_id, conversation_id, user_id),
    ).fetchone():
        return False
    with c.cursor() as cur:
        cur.executemany(
            "INSERT INTO messages (id, thread_id, role, content) VALUES (%s, %s, %s, %s)",
            [(uuid.uuid4().hex, thread_id, role, text) for role, text in msgs],
        )
    if msgs:
        c.execute(
            "UPDATE threads SET title = left(%s, 60) WHERE id = %s AND title = ''",
            (msgs[0][1], thread_id),
        )
        c.execute(
            "UPDATE conversations c SET title = left(%s, 60), updated_at = (now() AT TIME ZONE 'utc') "
            "FROM threads t WHERE t.id = %s AND t.conversation_id = c.id "
            "AND t.user_id = c.user_id AND t.parent_id IS NULL AND c.id = %s "
            "AND c.user_id = %s AND c.title_locked = FALSE AND t.title = left(%s, 60)",
            (msgs[0][1], thread_id, conversation_id, user_id, msgs[0][1]),
        )
    else:
        c.execute(
            "UPDATE conversations SET updated_at = (now() AT TIME ZONE 'utc') WHERE id = %s AND user_id = %s",
            (conversation_id, user_id),
        )
    return True


def create_thread(thread_id, parent_id, msgs=(), edge=None, conversation_id=None, user_id=None):
    """Insert a thread, its edge ({"effective_constraints", "summary"} of the parent, stored as the
    fork's inherited set, overrides empty) and first messages in one transaction."""
    with db() as c:
        c.execute(
            "INSERT INTO threads (id, parent_id, conversation_id, user_id) VALUES (%s, %s, %s, %s)",
            (thread_id, parent_id, conversation_id, user_id),
        )
        if edge:
            c.execute(
                "INSERT INTO edge_constraints (child_id, parent_id, constraints, summary) VALUES (%s, %s, %s, %s)",
                (thread_id, parent_id, Jsonb(edge["effective_constraints"]), edge["summary"]),
            )
        if msgs:
            _append(c, thread_id, conversation_id, user_id, msgs)
        else:
            c.execute(
                "UPDATE conversations SET updated_at = (now() AT TIME ZONE 'utc') "
                "WHERE id = %s AND user_id = %s",
                (conversation_id, user_id),
            )


def add_messages(thread_id, conversation_id, user_id, msgs):
    """Append (role, content) pairs atomically."""
    with db() as c:
        return _append(c, thread_id, conversation_id, user_id, msgs)


def delete_thread(thread_id, conversation_id, user_id):
    """Delete a thread and all its descendants in one transaction. False if it doesn't exist.
    threads.parent_id has no ON DELETE CASCADE, so the subtree is selected explicitly; messages
    cascade from threads. Edge rows are removed first because edge_constraints.parent_id has no
    cascade either and PostgreSQL may check it before the child_id cascade has run."""
    with db() as c:
        if not c.execute(
            "SELECT 1 FROM threads WHERE id = %s AND conversation_id = %s AND user_id = %s",
            (thread_id, conversation_id, user_id),
        ).fetchone():
            return False
        c.execute(
            "WITH RECURSIVE sub(id) AS ("
            " SELECT id FROM threads WHERE id = %s AND conversation_id = %s AND user_id = %s"
            " UNION ALL SELECT t.id FROM threads t JOIN sub ON t.parent_id = sub.id"
            " WHERE t.conversation_id = %s AND t.user_id = %s"
            ") DELETE FROM edge_constraints WHERE child_id IN (SELECT id FROM sub)",
            (thread_id, conversation_id, user_id, conversation_id, user_id),
        )
        deleted = c.execute(
            "WITH RECURSIVE sub(id) AS ("
            " SELECT id FROM threads WHERE id = %s AND conversation_id = %s AND user_id = %s"
            " UNION ALL SELECT t.id FROM threads t JOIN sub ON t.parent_id = sub.id"
            " WHERE t.conversation_id = %s AND t.user_id = %s"
            ") DELETE FROM threads WHERE id IN (SELECT id FROM sub)",
            (thread_id, conversation_id, user_id, conversation_id, user_id),
        ).rowcount > 0
        if deleted:
            c.execute(
                "UPDATE conversations SET updated_at = (now() AT TIME ZONE 'utc') "
                "WHERE id = %s AND user_id = %s",
                (conversation_id, user_id),
            )
        return deleted


def get_thread_messages(thread_id, conversation_id, user_id):
    with db() as c:
        return c.execute(
            f"SELECT m.id, m.role, m.content, {TS.format('m.created_at')} AS created_at"
            " FROM messages m JOIN threads t ON t.id = m.thread_id "
            "WHERE m.thread_id = %s AND t.conversation_id = %s AND t.user_id = %s ORDER BY m.seq",
            (thread_id, conversation_id, user_id),
        ).fetchall()


def all_threads(conversation_id, user_id):
    """Every thread, oldest first, each with its ordered `messages` list and `edge` (None for roots)."""
    with db() as c:
        threads = [
            dict(r, messages=[], edge=_edge(r) if r["constraints"] is not None else None)
            for r in c.execute(
                f"SELECT t.id, t.parent_id, t.title, {TS.format('t.created_at')} AS created_at,"
                " e.constraints, e.overrides, e.summary"
                " FROM threads t LEFT JOIN edge_constraints e ON e.child_id = t.id "
                "WHERE t.conversation_id = %s AND t.user_id = %s ORDER BY t.seq",
                (conversation_id, user_id),
            )
        ]
        by_id = {t["id"]: t for t in threads}
        for m in c.execute(
            f"SELECT m.id, m.thread_id, m.role, m.content, {TS.format('m.created_at')} AS created_at "
            "FROM messages m JOIN threads t ON t.id = m.thread_id "
            "WHERE t.conversation_id = %s AND t.user_id = %s ORDER BY m.seq",
            (conversation_id, user_id),
        ):
            by_id[m["thread_id"]]["messages"].append(
                {k: m[k] for k in ("id", "role", "content", "created_at")}
            )
    return threads


def get_thread_ancestry(thread_id, conversation_id, user_id):
    """Root-thread messages ... this thread's messages, as [{"role", "content"}, ...].

    Returns [] for an unknown or None thread_id, so callers can pass a parent_id directly.
    """
    with db() as c:
        return c.execute(
            ANCESTRY_SQL,
            (thread_id, conversation_id, user_id, conversation_id, user_id),
        ).fetchall()


def get_edge(thread_id, conversation_id, user_id):
    """Constraint state + summary for a forked thread, None for a root thread."""
    with db() as c:
        r = c.execute(
            "SELECT e.* FROM edge_constraints e JOIN threads t ON t.id = e.child_id "
            "WHERE e.child_id = %s AND t.conversation_id = %s AND t.user_id = %s",
            (thread_id, conversation_id, user_id),
        ).fetchone()
    return r and _edge(r)


def _update(child_id, conversation_id, user_id, expr, arg):
    # `expr` is a constant from this module; the single UPDATE ... RETURNING is atomic (the row is
    # locked), so concurrent writers can't lose updates.
    with db() as c:
        r = c.execute(
            "UPDATE edge_constraints e SET overrides = " + expr + " "
            "FROM threads t WHERE e.child_id = %s AND t.id = e.child_id "
            "AND t.conversation_id = %s AND t.user_id = %s RETURNING e.*",
            (arg, child_id, conversation_id, user_id),
        ).fetchone()
        if r:
            c.execute(
                "UPDATE conversations SET updated_at = (now() AT TIME ZONE 'utc') "
                "WHERE id = %s AND user_id = %s",
                (conversation_id, user_id),
            )
    return r and _edge(r)


def set_override(child_id, conversation_id, user_id, patch):
    """Merge {field: value} into a fork's overrides (arrays replace). None if the thread has no parent edge."""
    return _update(child_id, conversation_id, user_id, "e.overrides || %s", Jsonb(patch))


def revoke_override(child_id, conversation_id, user_id, field):
    """Drop one field from a fork's overrides. None if the thread has no parent edge."""
    return _update(child_id, conversation_id, user_id, "e.overrides - %s::text", field)
