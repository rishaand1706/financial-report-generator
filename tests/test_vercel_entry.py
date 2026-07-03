"""Test the Vercel serverless entrypoint (api/index.py) imports and serves."""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_entry():
    path = os.path.join(ROOT, "api", "index.py")
    spec = importlib.util.spec_from_file_location("vercel_index", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_exposes_wsgi_app_and_handler():
    mod = _load_entry()
    assert mod.app is not None
    assert mod.handler is mod.app          # both names point at the Flask app


def test_health_through_entrypoint(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    mod = _load_entry()
    client = mod.app.test_client()
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.get_json()["status"] == "ok"
