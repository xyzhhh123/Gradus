from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from gradus.coding.memory_cli import main


def run(*args: str) -> tuple[int, str, str]:
    stdout = StringIO()
    stderr = StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = main(list(args))
    return code, stdout.getvalue(), stderr.getvalue()


def test_memory_cli_add_search_read_edit_delete(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"
    common = (
        "--workspace",
        str(workspace),
        "--home",
        str(home),
    )

    code, output, _ = run(
        *common,
        "add",
        "package-manager",
        "--path",
        "notes/package-manager.md",
        "--content",
        "# Package Manager\n\nUse pnpm.\n",
        "--priority",
        "pinned",
    )
    assert code == 0
    assert "revision=1" in output

    code, output, _ = run(
        *common,
        "priority",
        "package-manager",
        "user_explicit",
    )
    assert code == 0
    assert "user_explicit" in output

    code, output, _ = run(*common, "search", "pnpm")
    assert code == 0
    assert "package-manager" in output

    code, output, _ = run(*common, "read", "package-manager")
    assert code == 0
    assert "Use pnpm." in output

    code, output, _ = run(
        *common,
        "edit",
        "package-manager",
        "--content",
        "# Package Manager\n\nUse npm.\n",
    )
    assert code == 0
    assert "revision 2" in output

    code, output, _ = run(
        *common,
        "delete",
        "package-manager",
        "--yes",
    )
    assert code == 0
    assert "deleted" in output

    code, output, _ = run(*common, "list")
    assert code == 0
    assert "No active memory notes" in output


def test_memory_cli_add_accepts_representation_paths(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    home = tmp_path / "home"

    code, output, stderr = run(
        "--workspace",
        str(workspace),
        "--home",
        str(home),
        "add",
        "package-manager-topic",
        "--path",
        "topics/package-manager.md",
        "--content",
        "# Package Manager\n\nUse pnpm.\n",
    )

    assert code == 0
    assert stderr == ""
    assert "topics/package-manager.md" in output


def test_memory_cli_archive_restore_and_source_staleness(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "package.json").write_text(
        '{"packageManager":"npm@10"}\n',
        encoding="utf-8",
    )
    home = tmp_path / "home"
    common = (
        "--workspace",
        str(workspace),
        "--home",
        str(home),
    )
    assert run(
        *common,
        "add",
        "package-manager",
        "--path",
        "notes/package-manager.md",
        "--content",
        "# Package Manager\n\nUse npm.\n",
    )[0] == 0

    mismatch = run(
        *common,
        "source-add",
        "package-manager",
        "file",
        "package.json",
        "--fingerprint",
        "wrong",
    )
    assert mismatch[0] == 1
    assert "does not match" in mismatch[2]

    assert run(
        *common,
        "source-add",
        "package-manager",
        "file",
        "package.json",
    )[0] == 0

    archived = run(*common, "archive", "package-manager", "--yes")
    assert archived[0] == 0
    assert "archived" in archived[1]
    restored = run(*common, "restore", "package-manager")
    assert restored[0] == 0
    assert "restored" in restored[1]

    (workspace / "package.json").write_text(
        '{"packageManager":"pnpm@10"}\n',
        encoding="utf-8",
    )
    checked = run(*common, "check-sources")
    assert checked[0] == 0
    assert "stale_notes=1" in checked[1]
    listed = run(*common, "list")
    assert listed[0] == 0
    assert "package-manager" not in listed[1]
