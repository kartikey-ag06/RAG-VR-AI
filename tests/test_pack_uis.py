"""Smoke tests for pack consoles and deployment routing."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

import app as backend

client = TestClient(backend.app)
ROOT = Path(__file__).resolve().parents[1]


def _check_ui_hygiene(html: str):
    assert "Authorization" in html and "Bearer" in html
    assert "X-VR-Token" in html
    assert "URL.createObjectURL" in html
    assert "history.replaceState" in html
    assert "getUserMedia(" not in html
    assert "?token=" not in html


def test_healthcare_console_ui_served_and_clean():
    r = client.get("/healthcare")
    assert r.status_code == 200
    assert "text/html" in r.headers.get("content-type", "")
    html = r.text
    _check_ui_hygiene(html)
    assert "/api/v1/packs/healthcare_sop/topics" in html
    assert "/api/v1/packs/healthcare_sop/checklist" in html
    assert "/api/v1/ask" in html
    assert "/api/v1/agent/run" in html


def test_warehouse_supervisor_ui_served_and_clean():
    r = client.get("/warehouse")
    assert r.status_code == 200
    assert "text/html" in r.headers.get("content-type", "")
    html = r.text
    _check_ui_hygiene(html)
    assert "/api/v1/packs/warehouse_qc/summary" in html
    assert "/api/v1/packs/warehouse_qc/lots" in html
    assert "/release" in html
    assert "/api/v1/agent/run" in html
    assert "/api/v1/agent/approvals/" in html
    assert "/api/v1/ask" in html


def test_static_html_files_exist():
    assert (ROOT / "backend" / "packs" / "healthcare_sop" / "static" / "dashboard.html").is_file()
    assert (ROOT / "backend" / "packs" / "warehouse_qc" / "static" / "dashboard.html").is_file()


def test_sector_routes_match_in_both_vercel_project_roots():
    paths = {
        "/qsr-opening", "/qsr-opening/:path*",
        "/cold-chain", "/cold-chain/capture", "/cold-chain/admin",
        "/cold-chain/app.js", "/cold-chain/offline.js", "/cold-chain/sw.js", "/cold-chain/companion.js",
        "/safety-simulator", "/safety-simulator/:path*",
        "/product-library",
    }
    for project in (ROOT, ROOT / "glasses_app"):
        config = json.loads((project / "vercel.json").read_text(encoding="utf-8"))
        rewrites = {entry["source"]: entry["destination"] for entry in config["rewrites"]}
        assert {path: rewrites.get(path) for path in paths} == {
            path: "https://vr-rag-backend.onrender.com" + path for path in paths
        }, project


def test_cold_chain_phone_and_qa_share_the_companion_capable_shell():
    for path in ("/cold-chain/capture", "/cold-chain/admin"):
        response = client.get(path)
        assert response.status_code == 200
        assert "/cold-chain/companion.js" in response.text
        assert "?token=" not in response.text
    script = client.get("/cold-chain/app.js").text
    assert 'Authorization: "Bearer " + key' in script
    assert "?token=" not in script
    assert "coldChainReceiveFrame" in client.get("/cold-chain/companion.js").text
    worker = client.get("/cold-chain/sw.js")
    assert worker.headers["Service-Worker-Allowed"] == "/cold-chain"
    assert "/cold-chain/capture" in worker.text


def test_product_workspace_entry_points_and_assets_are_served():
    for path in (
        "/workspace", "/admin", "/expert", "/product-library", "/cold-chain",
        "/cold-chain/admin", "/cold-chain/capture", "/qsr-opening",
        "/warehouse", "/healthcare", "/procops", "/safety-simulator",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["content-type"].startswith("text/html"), path
        assert "/theme/product-ui.css" in response.text, path

    for path, media_type in (
        ("/theme/product-ui.css", "text/css"),
        ("/theme/vr-shell.js", "javascript"),
        ("/theme/product-library.js", "javascript"),
        ("/theme/work-queue.js", "javascript"),
        ("/cold-chain/app.js", "javascript"),
        ("/qsr-opening/app.js", "javascript"),
        ("/safety-simulator/app.js", "javascript"),
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert media_type in response.headers["content-type"], path

    assert 'href="/cold-chain"' in client.get("/workspace").text
    assert 'href="/procops"' in client.get("/workspace").text
    shell = client.get("/theme/vr-shell.js").text
    assert "/product-library" in shell
    assert "'/procops'" not in shell


def test_product_consoles_and_library_use_shared_top_navigation():
    for path in ("/expert", "/procops", "/admin", "/product-library", "/upload"):
        html = client.get(path).text
        assert 'src="/theme/vr-shell.js"' in html, path
        assert '<body class="product-ui' in html, path
        assert '<aside class="workflow-rail">' not in html, path
    expert = client.get("/expert").text
    assert 'id="remote"' in expert and 'id="chat"' in expert and '/api/expert/rooms' in expert
    library = client.get("/product-library").text
    assert '<main class="document-library"' in library
    assert 'id="library-credential"' in library
    assert '/theme/product-library.js' in library
