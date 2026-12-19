import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

import auth
import db
import main

USER_ID = "00000000-0000-0000-0000-000000000001"


def new_conversation(user_id=USER_ID):
    return db.create_conversation(user_id)["id"]


def create_thread(conversation_id, thread_id, parent_id=None, msgs=(), edge=None, user_id=USER_ID):
    return db.create_thread(
        thread_id,
        parent_id,
        msgs,
        edge,
        conversation_id=conversation_id,
        user_id=user_id,
    )


def create_v3_schema_with_legacy_rows():
    with db.db() as c:
        c.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, "
            "applied_at TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc'))"
        )
        for version, migration in db.MIGRATIONS[:3]:
            c.execute(migration)
            c.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
        c.execute(
            "INSERT INTO threads (id, parent_id, title, created_at) "
            "VALUES ('legacy-root', NULL, 'legacy title', '2026-01-01 00:00:00')"
        )
        c.execute(
            "INSERT INTO threads (id, parent_id, title, created_at) "
            "VALUES ('legacy-child', 'legacy-root', 'branch', '2026-01-02 00:00:00')"
        )
        c.execute(
            "INSERT INTO messages (id, thread_id, role, content) VALUES "
            "('legacy-message', 'legacy-root', 'user', 'preserve this')"
        )
        c.execute(
            "INSERT INTO edge_constraints (child_id, parent_id, constraints, summary, overrides) "
            "VALUES ('legacy-child', 'legacy-root', '{\"language\":\"python\"}', 'summary', '{\"language\":\"go\"}')"
        )


def test_missing_database_url(monkeypatch):  # no PostgreSQL needed
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.close()
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        db.init()


def test_init_is_idempotent_and_concurrency_safe(pg):
    ts = [threading.Thread(target=db.init) for _ in range(4)]  # simultaneous cold starts
    [t.start() for t in ts]
    [t.join() for t in ts]
    db.init()
    with db.db() as c:
        assert [r["version"] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3, 4]


def test_legacy_tree_migration_preserves_conversation_data(pg, monkeypatch):
    monkeypatch.setenv("LEGACY_OWNER_USER_ID", USER_ID)
    create_v3_schema_with_legacy_rows()
    db.init()

    conversation = db.get_conversation("legacy-root", USER_ID)
    assert conversation["title"] == "legacy title"
    threads = db.all_threads("legacy-root", USER_ID)
    assert [thread["id"] for thread in threads] == ["legacy-root", "legacy-child"]
    assert threads[1]["parent_id"] == "legacy-root"
    assert db.get_thread_messages("legacy-root", "legacy-root", USER_ID)[0]["content"] == "preserve this"
    edge = db.get_edge("legacy-child", "legacy-root", USER_ID)
    assert edge["overrides"] == {"language": "go"}
    assert edge["effective_constraints"]["language"] == "go"


def test_legacy_migration_requires_owner_and_rolls_back(pg, monkeypatch):
    monkeypatch.delenv("LEGACY_OWNER_USER_ID", raising=False)
    create_v3_schema_with_legacy_rows()
    with pytest.raises(RuntimeError, match="LEGACY_OWNER_USER_ID"):
        db.init()
    with db.db() as c:
        assert c.execute(
            "SELECT count(*) AS n FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = 'conversations'"
        ).fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM schema_migrations WHERE version = 4").fetchone()["n"] == 0


def test_ordering_ancestry_and_unicode(pg):
    db.init()
    conversation_id = new_conversation()
    create_thread(conversation_id, "a", msgs=[("user", "q1 ✓"), ("assistant", "a1")])
    create_thread(
        conversation_id,
        "b",
        "a",
        [("user", "q2"), ("assistant", "a2")],
        {"effective_constraints": {"language": "go"}, "summary": "s"},
    )
    db.add_messages("a", conversation_id, USER_ID, [("user", "q3"), ("assistant", "a3")])
    assert [m["content"] for m in db.get_thread_messages("a", conversation_id, USER_ID)] == ["q1 ✓", "a1", "q3", "a3"]
    assert [m["content"] for m in db.get_thread_ancestry("b", conversation_id, USER_ID)] == ["q1 ✓", "a1", "q3", "a3", "q2", "a2"]
    assert db.get_thread_ancestry("b", conversation_id, "different-user") == []
    assert db.get_thread_ancestry(None, conversation_id, USER_ID) == []
    assert db.get_thread_ancestry("nope", conversation_id, USER_ID) == []
    threads = db.all_threads(conversation_id, USER_ID)
    assert [t["id"] for t in threads] == ["a", "b"]
    assert threads[0]["edge"] is None
    assert threads[1]["edge"]["effective_constraints"] == {"language": "go"}
    assert db.get_thread_messages("a", conversation_id, USER_ID)[0]["created_at"][4] == "-"
    assert len(db.get_thread_messages("a", conversation_id, USER_ID)[0]["created_at"]) == 19
    assert threads[0]["title"] == "q1 ✓"


def test_delete_subtree_cascades(pg):
    db.init()
    conversation_id = new_conversation()
    e = {"effective_constraints": {}, "summary": ""}
    create_thread(conversation_id, "r", msgs=[("user", "x"), ("assistant", "y")])
    create_thread(conversation_id, "c", "r", [("user", "x")], e)
    create_thread(conversation_id, "g", "c", [("user", "x")], e)
    create_thread(conversation_id, "other", msgs=[("user", "x")])
    assert db.delete_thread("c", conversation_id, USER_ID)
    assert not db.delete_thread("c", conversation_id, USER_ID)
    assert [t["id"] for t in db.all_threads(conversation_id, USER_ID)] == ["r", "other"]
    with db.db() as c:
        assert c.execute("SELECT count(*) AS n FROM edge_constraints").fetchone()["n"] == 0
        assert c.execute("SELECT count(*) AS n FROM messages WHERE thread_id IN ('c','g')").fetchone()["n"] == 0


def test_integrity_errors_and_rollback(pg):
    db.init()
    conversation_id = new_conversation()
    create_thread(conversation_id, "a")
    with pytest.raises(db.IntegrityError):
        create_thread(conversation_id, "a")  # duplicate id
    with pytest.raises(db.IntegrityError):
        create_thread(conversation_id, "x", "missing-parent")  # FK still enforced
    with pytest.raises(db.IntegrityError):
        db.add_messages("a", conversation_id, USER_ID, [("user", "ok"), ("robot", "bad role")])
    assert db.get_thread_messages("a", conversation_id, USER_ID) == []


def test_concurrent_overrides_do_not_lose_updates(pg):
    db.init()
    conversation_id = new_conversation()
    create_thread(conversation_id, "r")
    create_thread(conversation_id, "c", "r", edge={"effective_constraints": {}, "summary": ""})
    fields = {"language": "go", "database": "pg", "style_rules": ["x"]}
    ts = [
        threading.Thread(target=db.set_override, args=("c", conversation_id, USER_ID, {k: v}))
        for k, v in fields.items()
    ]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert db.get_edge("c", conversation_id, USER_ID)["overrides"] == fields


def test_database_outage_returns_503(pg, monkeypatch):
    monkeypatch.setattr(main, "llm", lambda m, **kw: "ok")
    main.app.dependency_overrides[auth.current_user] = lambda: auth.User(USER_ID, "owner@gmail.com")
    with TestClient(main.app) as client:
        def boom(*a, **k):
            raise db.OperationalError("connection refused")
        monkeypatch.setattr(db, "list_conversations", boom)
        r = client.get("/api/conversations")
        assert r.status_code == 503 and r.json() == {"detail": "database unavailable"}
    main.app.dependency_overrides.pop(auth.current_user, None)


def test_duplicate_thread_id_is_409(pg, monkeypatch):
    monkeypatch.setattr(main, "llm", lambda m, **kw: "ok")
    main.app.dependency_overrides[auth.current_user] = lambda: auth.User(USER_ID, "owner@gmail.com")
    with TestClient(main.app) as client:
        conversation_id = client.post("/api/conversations").json()["id"]
        path = f"/api/conversations/{conversation_id}/threads"
        assert client.post(path, json={"id": "t1"}).status_code == 201
        assert client.post(path, json={"id": "t1"}).status_code == 409
    main.app.dependency_overrides.pop(auth.current_user, None)


def make_sqlite(path, version=3):
    s = sqlite3.connect(path)
    s.executescript(
        """
        CREATE TABLE threads (id TEXT PRIMARY KEY, parent_id TEXT, title TEXT NOT NULL DEFAULT '', created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE messages (id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE edge_constraints (child_id TEXT PRIMARY KEY, parent_id TEXT NOT NULL, constraints TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '', overrides TEXT NOT NULL DEFAULT '{}');
        INSERT INTO threads VALUES ('child', 'root', 'kid', '2026-01-02 03:04:05');   -- child inserted BEFORE its parent on purpose
        INSERT INTO threads VALUES ('root', NULL, 'rootq', '2026-01-01 00:00:00');
        INSERT INTO messages VALUES ('m1', 'root', 'user', 'hello ✓', '2026-01-01 00:00:00');
        INSERT INTO messages VALUES ('m2', 'root', 'assistant', 'hi', '2026-01-01 00:00:00');
        INSERT INTO messages VALUES ('m3', 'child', 'user', 'fork q', '2026-01-02 03:04:05');
        INSERT INTO edge_constraints VALUES ('child', 'root', '{"language": "python", "style_rules": ["a"]}', 'sum', '{"language": "go"}');
        """
    )
    s.execute(f"PRAGMA user_version = {version}")
    s.commit()
    s.close()


def test_sqlite_import(pg, tmp_path):
    mig = pytest.importorskip("migrate_sqlite_to_postgres")
    src = tmp_path / "old.db"
    make_sqlite(src)
    before = src.read_bytes()
    counts = mig.import_data(*mig.read_sqlite(src))
    assert counts == (2, 3, 1)
    assert src.read_bytes() == before  # SQLite file untouched
    assert [t["id"] for t in db.all_threads()] == ["root", "child"]  # parents first
    assert [m["content"] for m in db.get_thread_messages("root")] == ["hello ✓", "hi"]
    assert db.get_thread_messages("child")[0]["created_at"] == "2026-01-02 03:04:05"
    e = db.get_edge("child")
    assert e["overrides"] == {"language": "go"} and e["effective_constraints"]["language"] == "go" and e["summary"] == "sum"
    with pytest.raises(SystemExit, match="already contains threads"):
        mig.import_data(*mig.read_sqlite(src))  # refuses to import twice


def test_sqlite_import_rejects_wrong_version(tmp_path):  # no PostgreSQL needed
    mig = pytest.importorskip("migrate_sqlite_to_postgres")
    src = tmp_path / "old.db"
    make_sqlite(src, version=1)
    with pytest.raises(SystemExit, match="schema version"):
        mig.read_sqlite(src)


def test_delete_api(pg, monkeypatch):
    monkeypatch.setattr(main, "llm", lambda m, **kw: "ok")
    main.app.dependency_overrides[auth.current_user] = lambda: auth.User(USER_ID, "owner@gmail.com")
    with TestClient(main.app) as client:
        conversation_id = client.post("/api/conversations").json()["id"]
        thread_path = f"/api/conversations/{conversation_id}/threads"
        thread_id = client.post(thread_path, json={"id": "t1", "content": "hi"}).json()["thread_id"]
        delete_path = f"{thread_path}/{thread_id}"
        result = client.delete(delete_path)
        assert result.status_code == 200
        assert result.json() == {"conversation_id": conversation_id, "nodes": [], "edges": []}
        assert client.delete(delete_path).status_code == 404
    main.app.dependency_overrides.pop(auth.current_user, None)
