import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

import server
import tools.control_plane as control_plane
import tools.second_brain as second_brain
from harness import HarnessRun


def test_control_plane_status_is_summary_only(monkeypatch):
    monkeypatch.setattr(
        control_plane,
        "control_plane_status",
        lambda *, limit: {
            "status": "completed",
            "knowledge": {"count": 4, "recent": [{"token": "must-not-leak"}]},
            "approvals": [{"receipt": "must-not-leak"}],
            "coverage": [{"path": "private-path"}],
        },
    )
    monkeypatch.setattr(server.shutil, "which", lambda command: command == "agent-desktop")

    payload = asyncio.run(server.get_control_plane_status())

    assert payload["local_only"] is True
    assert payload["automation"] == "manual_approval_required"
    assert payload["summary"] == {
        "knowledge_records": 4,
        "approval_records": 1,
        "coverage_records": 1,
    }
    assert payload["tools"]["agent_desktop"]["available"] is True
    assert payload["tools"]["rea"]["available"] is False
    assert "must-not-leak" not in str(payload)
    assert "private-path" not in str(payload)


def test_execution_routes_require_api_key(monkeypatch):
    monkeypatch.delenv("HARNESS_API_KEY", raising=False)
    monkeypatch.delenv("HARNESS_ALLOW_UNAUTHENTICATED_LOCAL_EXECUTION", raising=False)

    with TestClient(server.app) as client:
        response = client.post("/api/run/stream", json={"task": "must not run"})

    assert response.status_code == 503
    assert response.json()["detail"] == "HARNESS_API_KEY is required for execution endpoints"


def test_failed_swarm_apply_restores_backups(monkeypatch):
    import support_tools

    session = {
        "state": "pending_apply",
        "final_result": {},
        "target_files": ["server.py"],
        "suggested_patch": "patch",
        "logs": [],
    }
    restored = []
    monkeypatch.setattr(server, "get_swarm_session", lambda _id: session)
    monkeypatch.setattr(server, "cas_swarm_state", lambda *_args: True)
    monkeypatch.setattr(server, "save_swarm_session", lambda _session: None)
    monkeypatch.setattr(
        support_tools,
        "swarm_step_apply_and_test",
        lambda *_args: {
            "status": "failed",
            "logs": [],
            "backup_paths": ["backup-a"],
            "patch_applied_successfully": True,
            "message": "test failed",
        },
    )
    monkeypatch.setattr(support_tools, "_restore_session_backups", lambda paths: restored.extend(paths))

    result = asyncio.run(server.api_swarm_proceed("swarm-test", server.SwarmProceedBody()))

    assert result["state"] == "failed"
    assert restored == ["backup-a"]


def test_swarm_cancel_restores_before_terminal_state(monkeypatch):
    import support_tools

    session = {
        "state": "pending_apply",
        "final_result": {"backup_paths": ["backup-a"]},
        "logs": [],
    }
    events = []
    monkeypatch.setattr(server, "get_swarm_session", lambda _id: session)
    monkeypatch.setattr(
        server,
        "cas_swarm_state",
        lambda _id, _expected, new: events.append(new) or True,
    )
    monkeypatch.setattr(server, "save_swarm_session", lambda _session: None)
    monkeypatch.setattr(support_tools, "_restore_session_backups", lambda _paths: events.append("restored"))

    result = asyncio.run(server.api_swarm_cancel("swarm-test"))

    assert result["state"] == "cancelled"
    assert events == ["_locking_pending_apply", "restored", "cancelled"]


def test_second_brain_status_hides_absolute_vault_path(monkeypatch, tmp_path):
    vault = tmp_path / "Second Brain"
    (vault / "inbox").mkdir(parents=True)
    (vault / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
    (vault / "inbox" / "idea.md").write_text("# Idea\n", encoding="utf-8")
    monkeypatch.setenv("SECOND_BRAIN_VAULT", str(vault))

    status = second_brain.vault_status()

    assert status["ready"] is True
    assert status["counts"]["notes"] == 1
    assert status["counts"]["inbox"] == 1
    assert status["recent"][0]["path"] == "inbox/idea.md"
    assert str(vault) not in str(status)


def test_second_brain_save_requires_key_and_confirmation(monkeypatch, tmp_path):
    vault = tmp_path / "Second Brain"
    (vault / "inbox").mkdir(parents=True)
    (vault / "AGENTS.md").write_text("# rules\n", encoding="utf-8")
    monkeypatch.setenv("SECOND_BRAIN_VAULT", str(vault))
    monkeypatch.setenv("HARNESS_API_KEY", "test-key")
    server._second_brain_previews.clear()

    with TestClient(server.app) as client:
        preview = client.post(
            "/api/second-brain/preview",
            json={"title": "Idea one", "content": "Keep this.", "doc_type": "idea"},
        )
        assert preview.status_code == 200
        assert list((vault / "inbox").glob("*.md")) == []

        denied = client.post("/api/second-brain/save", json={"preview_id": preview.json()["preview_id"]})
        assert denied.status_code == 401

        saved = client.post(
            "/api/second-brain/save",
            headers={"X-API-Key": "test-key"},
            json={"preview_id": preview.json()["preview_id"]},
        )

    assert saved.status_code == 200
    created = vault / saved.json()["path"]
    assert created.is_file()
    assert "stable_id: oc://second-brain/" in created.read_text(encoding="utf-8")


def test_background_job_runs_persists_result_and_can_cancel(monkeypatch, tmp_path):
    db_path = tmp_path / "jobs.db"
    monkeypatch.setattr(server, "get_finops_db_path", lambda: str(db_path))
    monkeypatch.setenv("HARNESS_API_KEY", "test-key")
    server.init_db()

    async def fake_run(_self, task):
        return HarnessRun(
            run_id="run-test",
            original_task=task,
            manager_plan={},
            agent_results=[],
            final_summary="finished in background",
            total_duration_ms=1,
            status="success",
        )

    monkeypatch.setattr(server.AgentHarness, "run", fake_run)
    queued = server._queue_background_job("check this repo")
    claimed = server._claim_background_job()
    assert claimed["job_id"] == queued["job_id"]
    asyncio.run(server._run_background_job(claimed))
    completed = server._get_background_job(queued["job_id"])
    assert completed["state"] == "completed"
    assert completed["result"]["final_summary"] == "finished in background"

    pending = server._queue_background_job("cancel this task")
    cancelled = asyncio.run(server.cancel_background_job(pending["job_id"], "test-key"))
    assert cancelled["state"] == "cancelled"
