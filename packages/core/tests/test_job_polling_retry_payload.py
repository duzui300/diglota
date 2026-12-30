"""Tests verifying active job polling omits retry_params while failed jobs retain it."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.schemas.jobs import JobResponse, JobsListResponse
from app.config import Settings
from app.jobs import CANCELLED, DONE, FAILED, QUEUED, RUNNING, Job
from app.server import App, create_app


def _wait_for(predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_job_to_dict_omits_retry_params_except_for_failed_status() -> None:
    payload = {
        "html": "<article>" + ("x" * 200_000) + "</article>",
        "source_url": "https://example.com/article",
        "title_hint": "Large Capture",
        "level": "B1",
        "language_pair": "en-es",
    }

    for status in (QUEUED, RUNNING, DONE, CANCELLED):
        job = Job(
            id=f"job-{status}",
            kind="import",
            title=f"Job {status}",
            status=status,
            retry_params=dict(payload),
        )
        serialized = job.to_dict()
        assert serialized["retry_params"] is None
        assert len(json.dumps(serialized).encode("utf-8")) < 2048
        validated = JobResponse.model_validate(serialized)
        assert validated.retry_params is None

    failed_job = Job(
        id="job-failed",
        kind="import",
        title="Job failed",
        status=FAILED,
        error="HTTP 503",
        retryable=True,
        retry_params=dict(payload),
    )
    failed_serialized = failed_job.to_dict()
    assert failed_serialized["retry_params"] == payload
    validated_failed = JobResponse.model_validate(failed_serialized)
    assert validated_failed.retry_params is not None
    assert validated_failed.retry_params.html == payload["html"]
    assert validated_failed.retry_params.source_url == payload["source_url"]


def test_job_api_and_sse_omit_active_retry_params_and_expose_on_failure(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    data_dir = tmp_path / "data"
    corpus_dir.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    settings = Settings(corpus_dir=corpus_dir, data_dir=data_dir)
    application = App(settings)
    large_html = "<article><p>" + ("word " * 80_000) + "</p></article>"
    retry_params = {
        "html": large_html,
        "source_url": "https://example.com/big",
        "title_hint": "Big Page",
        "level": "B1",
        "weave": "chunk",
        "language_pair": "en-es",
    }

    release = threading.Event()
    started = threading.Event()

    def failing_work(ctx) -> dict:
        started.set()
        ctx.step("weaving", done=1, total=4, detail="passage 1 of 4")
        release.wait(5.0)
        raise RuntimeError("upstream timeout")

    channel = application.jobs.subscribe()
    try:
        fastapi_app = create_app(application)
        with TestClient(fastapi_app) as client:
            job = application.jobs.submit(
                kind="import",
                title="Big Page",
                work=failing_work,
                language_pair="en-es",
                retry_params=retry_params,
            )
            assert started.wait(5.0)
            assert _wait_for(lambda: application.jobs.get(job.id).step == "weaving")

            # Active GET /api/jobs/{job_id} omits retry_params and stays < 2 KiB
            active_resp = client.get(f"/api/jobs/{job.id}")
            assert active_resp.status_code == 200
            assert len(active_resp.content) < 2048
            active_data = active_resp.json()
            assert active_data["status"] == RUNNING
            assert active_data["retry_params"] is None
            JobResponse.model_validate(active_data)

            # Active GET /api/jobs also omits retry_params
            list_resp = client.get("/api/jobs")
            assert list_resp.status_code == 200
            assert len(list_resp.content) < 2048
            list_data = list_resp.json()
            JobsListResponse.model_validate(list_data)
            assert list_data["jobs"][0]["retry_params"] is None

            # Active SSE events published while queued/running omit retry_params
            active_events = []
            while not channel.empty():
                active_events.append(json.loads(channel.get_nowait()))
            assert active_events
            for evt in active_events:
                if evt.get("type") == "job":
                    assert evt["job"]["retry_params"] is None

            # Let the job fail and verify retry_params is now exposed for Retry / Switch to Paste
            release.set()
            assert _wait_for(lambda: application.jobs.get(job.id).status == FAILED)

            failed_resp = client.get(f"/api/jobs/{job.id}")
            assert failed_resp.status_code == 200
            failed_data = failed_resp.json()
            assert failed_data["status"] == FAILED
            assert failed_data["retry_params"]["html"] == large_html
            assert failed_data["retry_params"]["source_url"] == "https://example.com/big"
            JobResponse.model_validate(failed_data)

            # SSE terminal failure event includes retry_params
            terminal_events = []
            while not channel.empty():
                terminal_events.append(json.loads(channel.get_nowait()))
            failed_events = [
                e for e in terminal_events if e.get("type") == "job" and e["job"]["status"] == FAILED
            ]
            assert failed_events
            assert failed_events[-1]["job"]["retry_params"]["html"] == large_html
    finally:
        release.set()
        application.jobs.unsubscribe(channel)
        application.jobs.stop()
        application.store.close()
