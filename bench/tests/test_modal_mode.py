"""Offline tests for the optional Modal agent executor."""

from __future__ import annotations

import json
import tarfile
import tempfile
from pathlib import Path

from bench import modal_mode
from gradus.ai.base import ModelSpec
from gradus.coding.config import Settings


def _settings() -> Settings:
    return Settings(
        spec=ModelSpec(
            provider="openai_compat",
            model="test-model",
            base_url="https://api.example.com/v1",
            context_window=128000,
            max_output_tokens=8192,
        ),
        api_key="secret-key",
        headers={"X-Test": "one"},
        explicit_headers={"X-Test": "one"},
    )


def test_agent_env_transfers_model_configuration():
    env = modal_mode._agent_env(_settings(), max_turns=42)

    assert env["GRADUS_PROVIDER"] == "openai_compat"
    assert env["GRADUS_MODEL"] == "test-model"
    assert env["GRADUS_BASE_URL"] == "https://api.example.com/v1"
    assert env["GRADUS_API_KEY"] == "secret-key"
    assert env["GRADUS_HEADERS"] == "X-Test=one"
    assert env["GRADUS_MAX_TURNS"] == "42"
    assert env["GRADUS_SANDBOX"] == "local"


def test_model_domain_is_extracted_for_allowlist():
    assert modal_mode._model_domains(_settings()) == ["api.example.com"]


def test_archive_directory_round_trips():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "workspace"
        source.mkdir()
        (source / "README.md").write_text("hello\n", encoding="utf-8")
        archive = root / "repo.tar.gz"

        modal_mode._archive_directory(source, archive)

        with tarfile.open(archive, "r:gz") as handle:
            names = set(handle.getnames())
        assert "./README.md" in names


def test_result_loader_keeps_known_fields():
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp)
        (output / "x__y-1.json").write_text(
            json.dumps({
                "status": "done",
                "turns": 3,
                "input": 100,
                "unknown": "ignored",
            }),
            encoding="utf-8",
        )

        result = modal_mode._read_result("x__y-1", output, wall_seconds=12.5)

    assert result.id == "x__y-1"
    assert result.turns == 3
    assert result.input == 100
    assert result.wall_seconds == 12.5
