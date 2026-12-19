import pytest
from fastapi.testclient import TestClient

import auth
import main

USER_A = "00000000-0000-0000-0000-000000000001"
USER_B = "00000000-0000-0000-0000-000000000002"
EXTRACT = '{"constraints": {"language": "python", "database": "sqlite", "style_rules": ["Use async"]}, "summary": "s"}'
calls = []


@pytest.fixture
def c(pg, monkeypatch):
    main.app.dependency_overrides[auth.current_user] = lambda: auth.User(USER_A, "owner@gmail.com")
    monkeypatch.setattr(
        main,
        "llm",
        lambda messages, **kwargs: (
            calls.append(messages),
            EXTRACT if "response_format" in kwargs else "ok",
        )[1],
    )
    calls.clear()
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.pop(auth.current_user, None)


def new_conversation(client):
    return client.post("/api/conversations").json()["id"]


def create_root(client, conversation_id, content="hi"):
    return client.post(
        f"/api/conversations/{conversation_id}/threads",
        json={"content": content},
    ).json()["thread_id"]


def fork(client, conversation_id, parent_id):
    response = client.post(
        f"/api/conversations/{conversation_id}/threads",
        json={"parent_id": parent_id},
    )
    assert response.status_code == 201
    return response.json()["thread_id"]


def node_data(client, conversation_id, thread_id):
    graph = client.get(f"/api/conversations/{conversation_id}").json()
    return next(node["data"] for node in graph["nodes"] if node["id"] == thread_id)


def test_chat_prompt_separates_chat_replies_from_api_json(monkeypatch):
    captured = []
    monkeypatch.setattr(main, "llm", lambda messages, **kwargs: captured.append(messages) or "ok")

    assert main.complete([{"role": "user", "content": "explain this"}]) == "ok"
    assert "not HTTP responses" in captured[-1][0]["content"]
    assert "plain prose" in captured[-1][0]["content"]
    assert "offer a compliant alternative" in captured[-1][0]["content"]
    assert "generic apology" in captured[-1][0]["content"]

    edge = {"effective_constraints": {"database": "postgres"}, "summary": "parent context"}
    assert main.complete([{"role": "user", "content": "explain this"}], edge) == "ok"
    assert "not HTTP responses" in captured[-1][0]["content"]
    assert "MUST be postgres" in captured[-1][0]["content"]
    assert "safe alternative" in captured[-1][0]["content"]


def test_constraint_override_and_fork_inherit(c):
    conversation_id = new_conversation(c)
    root_id = create_root(c, conversation_id)
    child_id = fork(c, conversation_id, root_id)
    assert node_data(c, conversation_id, child_id)["inherited_constraints"]["language"] == "python"

    path = f"/api/conversations/{conversation_id}/threads/{child_id}/constraints"
    response = c.put(path, json={"language": "javascript"})
    assert response.status_code == 200
    assert response.json()["effective_constraints"]["language"] == "javascript"
    c.post(
        f"/api/conversations/{conversation_id}/threads/{child_id}/messages",
        json={"content": "continue"},
    )
    assert "MUST be javascript" in calls[-1][0]["content"]
    grandchild_id = fork(c, conversation_id, child_id)
    assert node_data(c, conversation_id, grandchild_id)["inherited_constraints"]["language"] == "javascript"
    assert c.delete(f"{path}/language").json()["effective_constraints"]["language"] == "python"


def test_constraint_validation_and_root_rejection(c):
    conversation_id = new_conversation(c)
    root_id = create_root(c, conversation_id)
    child_id = fork(c, conversation_id, root_id)
    base = f"/api/conversations/{conversation_id}/threads"
    assert c.put(f"{base}/{root_id}/constraints", json={"language": "go"}).status_code == 404
    assert c.delete(f"{base}/{root_id}/constraints/language").status_code == 404
    assert c.put(f"{base}/{child_id}/constraints", json={"language": None}).status_code == 422
    assert c.put(f"{base}/{child_id}/constraints", json={"color": "red"}).status_code == 422
    assert c.delete(f"{base}/{child_id}/constraints/color").status_code == 422


def test_conversation_lifecycle_title_and_owner_isolation(pg, monkeypatch):
    active_user = [auth.User(USER_A, "owner@gmail.com")]
    main.app.dependency_overrides[auth.current_user] = lambda: active_user[0]
    monkeypatch.setattr(
        main,
        "llm",
        lambda messages, **kwargs: EXTRACT if "response_format" in kwargs else "assistant response",
    )

    with TestClient(main.app) as client:
        conversation_id = new_conversation(client)
        first = create_root(client, conversation_id, "A title from my first message")
        title = client.get(f"/api/conversations/{conversation_id}").json()["conversation"]["title"]
        assert title == "A title from my first message"
        client.post(
            f"/api/conversations/{conversation_id}/threads/{first}/messages",
            json={"content": "not the title"},
        )
        assert client.get(f"/api/conversations/{conversation_id}").json()["conversation"]["title"] == title
        fork(client, conversation_id, first)

        second_conversation = new_conversation(client)
        assert client.post(
            f"/api/conversations/{second_conversation}/threads",
            json={"parent_id": first},
        ).status_code == 404

        renamed = client.patch(
            f"/api/conversations/{conversation_id}",
            json={"title": "Pinned title"},
        )
        assert renamed.status_code == 200
        create_root(client, conversation_id, "A later root message")
        assert client.get(f"/api/conversations/{conversation_id}").json()["conversation"]["title"] == "Pinned title"

        active_user[0] = auth.User(USER_B, "another@gmail.com")
        assert client.get("/api/conversations").json()["conversations"] == []
        assert client.get(f"/api/conversations/{conversation_id}").status_code == 404
        assert client.patch(
            f"/api/conversations/{conversation_id}",
            json={"title": "not allowed"},
        ).status_code == 404
        assert client.delete(f"/api/conversations/{conversation_id}").status_code == 404
        assert client.post(
            f"/api/conversations/{second_conversation}/threads",
            json={"parent_id": first},
        ).status_code == 404

        active_user[0] = auth.User(USER_A, "owner@gmail.com")
        saved = client.get(f"/api/conversations/{conversation_id}").json()
        assert len(saved["nodes"]) == 3
        assert client.delete(f"/api/conversations/{conversation_id}").status_code == 200
        assert client.get(f"/api/conversations/{conversation_id}").status_code == 404

    main.app.dependency_overrides.pop(auth.current_user, None)


def test_protected_conversation_routes_require_auth(pg):
    with TestClient(main.app) as client:
        assert client.get("/api/conversations").status_code == 401
        assert client.post("/api/conversations").status_code == 401
        assert client.get("/api/auth/me").status_code == 401
