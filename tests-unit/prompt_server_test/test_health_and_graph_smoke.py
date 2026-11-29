"""API health, readiness, and node-graph workflow serialization smoke tests."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

import folder_paths
from app.frontend_management import FrontendManager
from studio.cli_args import DEFAULT_VERSION_STRING
from server import PromptServer

REPO_ROOT = Path(__file__).resolve().parents[2]

SAMPLE_NODE_GRAPH = {
    "id": "smoke-workflow-001",
    "revision": 1,
    "last_node_id": 3,
    "last_link_id": 2,
    "nodes": [
        {
            "id": 1,
            "type": "EmptyLatentImage",
            "pos": [100, 100],
            "widgets_values": [512, 512, 1],
        },
        {
            "id": 2,
            "type": "KSampler",
            "pos": [420, 100],
            "widgets_values": [42, "fixed", 20, 8.0, "euler", "normal", 1.0],
        },
        {
            "id": 3,
            "type": "SaveImage",
            "pos": [760, 100],
            "widgets_values": ["hanzo_smoke"],
        },
    ],
    "links": [
        [1, 1, 0, 2, 3, "LATENT"],
        [2, 2, 0, 3, 0, "IMAGE"],
    ],
    "groups": [],
    "config": {},
    "extra": {"ds": {"scale": 1.0, "offset": [0, 0]}},
    "version": 0.4,
}


@asynccontextmanager
async def isolated_studio_client(aiohttp_client, tmp_path):
    """Create a PromptServer test client backed by isolated temp directories."""
    orig_user_dir = folder_paths.get_user_directory()
    orig_input_dir = folder_paths.get_input_directory()

    user_dir = tmp_path / "user"
    input_dir = tmp_path / "input"
    user_dir.mkdir()
    input_dir.mkdir()

    folder_paths.set_user_directory(str(user_dir))
    folder_paths.set_input_directory(str(input_dir))
    prev_instance = getattr(PromptServer, "instance", None)

    loop = asyncio.get_running_loop()
    srv = PromptServer(loop)
    srv.add_routes()
    client = await aiohttp_client(srv.app)
    try:
        yield srv, client
    finally:
        folder_paths.set_user_directory(orig_user_dir)
        folder_paths.set_input_directory(orig_input_dir)
        PromptServer.instance = prev_instance


@pytest.mark.asyncio
async def test_health_ready_and_features_endpoints(aiohttp_client, tmp_path):
    """Health, readiness, features, and /prompt status endpoints respond cleanly."""
    async with isolated_studio_client(aiohttp_client, tmp_path) as (srv, client):
        for health_path in ("/health", "/api/health"):
            resp = await client.get(health_path)
            assert resp.status == 200
            assert await resp.json() == {"status": "ok"}

        for ready_path in ("/ready", "/api/ready"):
            resp = await client.get(ready_path)
            assert resp.status == 200
            assert await resp.json() == {"status": "ready"}

        orig_renderer = srv.renderer
        srv.renderer = None
        try:
            not_ready = await client.get("/ready")
            assert not_ready.status == 503
            assert await not_ready.json() == {"status": "not_ready"}
        finally:
            srv.renderer = orig_renderer

        features_resp = await client.get("/features")
        assert features_resp.status == 200
        features = await features_resp.json()
        assert features["supports_preview_metadata"] is True
        assert features["node_replacements"] is True

        prompt_status = await client.get("/prompt")
        assert prompt_status.status == 200
        assert await prompt_status.json() == {"exec_info": {"rendering": 0}}


@pytest.mark.asyncio
async def test_prompt_validation_rejects_empty_or_outputless_graph(aiohttp_client, tmp_path):
    """POST /prompt validates submitted prompt graphs without requiring GPU models."""
    async with isolated_studio_client(aiohttp_client, tmp_path) as (_, client):
        empty_resp = await client.post("/prompt", json={})
        assert empty_resp.status == 400
        empty_body = await empty_resp.json()
        assert empty_body["error"]["type"] == "no_prompt"

        outputless_graph = {
            "prompt": {
                "1": {
                    "class_type": "EmptyLatentImage",
                    "inputs": {"width": 64, "height": 64, "batch_size": 1},
                }
            }
        }
        resp = await client.post("/prompt", json=outputless_graph)
        assert resp.status == 400
        body = await resp.json()
        assert body["error"]["type"] == "prompt_no_outputs"


@pytest.mark.asyncio
async def test_node_graph_save_load_export_and_delete_roundtrip(aiohttp_client, tmp_path):
    """Workflow node graphs serialize cleanly through save, list, load, move, and delete."""
    async with isolated_studio_client(aiohttp_client, tmp_path) as (_, client):
        payload = json.dumps(SAMPLE_NODE_GRAPH).encode("utf-8")

        save_resp = await client.post(
            "/userdata/workflows%2Fsmoke_graph.json",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        assert save_resp.status == 200
        assert await save_resp.json() == "workflows/smoke_graph.json"

        conflict_resp = await client.post(
            "/userdata/workflows%2Fsmoke_graph.json?overwrite=false",
            data=payload,
        )
        assert conflict_resp.status == 409

        list_v2_resp = await client.get("/v2/userdata?path=workflows")
        assert list_v2_resp.status == 200
        entries = await list_v2_resp.json()
        assert any(
            item["path"] == "workflows/smoke_graph.json" and item["type"] == "file"
            for item in entries
        )

        load_resp = await client.get("/userdata/workflows%2Fsmoke_graph.json")
        assert load_resp.status == 200
        loaded = json.loads(await load_resp.text())
        assert loaded == SAMPLE_NODE_GRAPH

        move_resp = await client.post(
            "/userdata/workflows%2Fsmoke_graph.json/move/workflows%2Fsmoke_exported.json"
        )
        assert move_resp.status == 200
        assert await move_resp.json() == "workflows/smoke_exported.json"

        exported_resp = await client.get("/userdata/workflows%2Fsmoke_exported.json")
        assert exported_resp.status == 200
        assert json.loads(await exported_resp.text()) == SAMPLE_NODE_GRAPH

        del_resp = await client.delete("/userdata/workflows%2Fsmoke_exported.json")
        assert del_resp.status == 204
        missing_resp = await client.get("/userdata/workflows%2Fsmoke_exported.json")
        assert missing_resp.status == 404


def test_bundled_workflows_and_asset_paths_are_valid():
    """Bundled workflow JSON files and frontend/branding asset paths resolve cleanly."""
    workflow_files = sorted(
        list((REPO_ROOT / "user" / "default" / "workflows").rglob("*.json"))
        + list((REPO_ROOT / "blueprints").glob("*.json"))
    )
    assert len(workflow_files) > 0
    for wf_path in workflow_files:
        parsed = json.loads(wf_path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict), f"Expected JSON object in {wf_path}"

    for rel_path in (
        "web/login.html",
        "web/marketing/shell.css",
        "web/marketing/shell.js",
        "branding/favicon.ico",
        "branding/favicon.svg",
    ):
        assert (REPO_ROOT / rel_path).is_file(), f"Missing bundled asset: {rel_path}"

    web_root = Path(FrontendManager.init_frontend(DEFAULT_VERSION_STRING))
    assert (web_root / "index.html").is_file()
    asset_map = FrontendManager.template_asset_map()
    assert asset_map is None or len(asset_map) > 0
