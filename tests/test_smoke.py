from fastapi.testclient import TestClient

from webhooks.app import app


def test_healthz() -> None:
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_packages_import() -> None:
    import agents
    import hooks
    import quarterback
    import tools

    assert all(m.__doc__ for m in (agents, hooks, quarterback, tools))
