import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
COMPOSE_FILE = REPOSITORY_ROOT / "docker-compose.production.yml"


def test_production_compose_blocks_runtime_services_until_migration_succeeds(tmp_path):
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip(
            "Docker Compose is required to validate the production deployment graph"
        )

    env_file = tmp_path / "production.env"
    env_file.write_text("DJANGO_SECRET_KEY=test-secret\n")
    environment = {
        **os.environ,
        "ENV_FILE": str(env_file),
        "NEXT_PUBLIC_API_URL": "https://app.example.test",
        "POSTGRES_PASSWORD": "test-password",
        "AWS_ACCESS_KEY_ID": "test-access-key",
        "AWS_SECRET_ACCESS_KEY": "test-secret-key",
    }
    result = subprocess.run(
        [
            docker,
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "config",
            "--format",
            "json",
        ],
        cwd=REPOSITORY_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    services = json.loads(result.stdout)["services"]
    preflight = services["preflight"]
    migrate = services["migrate"]

    assert preflight["restart"] == "no"
    assert preflight["command"] == [
        "python",
        "manage.py",
        "check_docker_startup",
        "--initialize-storage",
    ]
    assert migrate["restart"] == "no"
    assert migrate["command"] == ["python", "manage.py", "migrate", "--noinput"]
    assert (
        migrate["depends_on"]["preflight"]["condition"]
        == "service_completed_successfully"
    )

    expected_pools = {
        "worker": ("celery", "metadata_contract", "topic_update", "search_index"),
        "ingestion-api-worker": (
            "bill",
            "bill_versions",
            "bill_votes",
            "bill_relationships",
            "representative_detail",
            "roll_call_vote",
            "committee_roster",
            "discovery",
            "vote_discovery",
        ),
        "ingestion-heavy-worker": ("document_download", "document_contract"),
        "similarity-worker": ("similarity",),
        "research-worker": ("research",),
        "enhancement-worker": ("enhancements",),
    }
    consumed = []
    for name, queues in expected_pools.items():
        command = services[name]["command"]
        assigned = tuple(command[command.index("-Q") + 1].split(","))
        assert assigned == queues
        consumed.extend(assigned)
        assert services[name]["image"] == services["api"]["image"]
        assert (
            services[name]["depends_on"]["migrate"]["condition"]
            == "service_completed_successfully"
        )
        assert not services[name].get("volumes")
    assert len(consumed) == len(set(consumed))
    assert "--max-tasks-per-child=50" in services["ingestion-heavy-worker"]["command"]

    for service_name in ("api", "beat"):
        assert services[service_name]["image"] == services["api"]["image"]
        assert (
            services[service_name]["depends_on"]["migrate"]["condition"]
            == "service_completed_successfully"
        )
    assert services["beat"]["volumes"]
    assert "--schedule=/app/beat/celerybeat-schedule" in services["beat"]["command"]
    assert services["redis"]["volumes"]
    assert "--appendonly" in services["redis"]["command"]

    assert "ports" not in services["api"]
    assert services["api"]["expose"] == ["8000"]
    assert not services["api"].get("volumes")
    assert services["api"]["environment"]["USE_LOCAL_DOCUMENT_STORAGE"] == "False"
    healthcheck_command = " ".join(services["api"]["healthcheck"]["test"])
    assert "X-Forwarded-Proto" in healthcheck_command
    assert "https" in healthcheck_command
