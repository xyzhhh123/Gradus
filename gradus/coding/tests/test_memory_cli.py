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
