"""Run the official SWE-bench Modal evaluator with its stale code patched.

swebench 5.0.2 still asks ``TestSpec`` for removed environment-build scripts.
The dataset already supplies ``TestSpec.image``. Copy the installed swebench
package, patch its Modal runtime to pull that image, and launch the official CLI
from the patched package so Modal uploads the corrected code to remote workers.
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

_PATCHED_TREE: tempfile.TemporaryDirectory[str] | None = None
_METHOD = re.compile(
    r"    @staticmethod\n"
    r"    def get_instance_image\(test_spec: TestSpec\) -> modal.Image:\n"
    r".*?"
    r"(?=\n\ndef get_log_dir)",
    re.DOTALL,
)
_REPLACEMENT = "    @staticmethod\n    def get_instance_image(test_spec: TestSpec) -> modal.Image:\n        return modal.Image.from_registry(test_spec.image)"


def _prepare_patched_package() -> None:
    global _PATCHED_TREE
    import swebench

    source = Path(swebench.__file__).resolve().parent
    _PATCHED_TREE = tempfile.TemporaryDirectory(prefix="swebench-modal-")
    target = Path(_PATCHED_TREE.name) / "swebench"
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    modal_file = target / "harness" / "modal_eval" / "run_evaluation_modal.py"
    text = modal_file.read_text(encoding="utf-8")
    patched, count = _METHOD.subn(_REPLACEMENT, text, count=1)
    if count != 1:
        raise RuntimeError("could not patch swebench Modal image builder")
    write_old = '''    def write_file(self, file_path: str, content: str):
        self.sandbox.open(file_path, "w").write(content)'''
    write_new = '''    def write_file(self, file_path: str, content: str):
        self.sandbox.filesystem.write_text(content, file_path)'''
    if write_old not in patched:
        raise RuntimeError("could not patch swebench Sandbox.open")
    patched = patched.replace(write_old, write_new, 1)
    cgroup_old = '        self.write_file("/sys/fs/cgroup/cpu/cpu.shares", "2048")\n'
    if cgroup_old not in patched:
        raise RuntimeError("could not patch swebench cgroup hack")
    patched = patched.replace(cgroup_old, "", 1)
    result_returns = patched.count("        return TestOutput(")
    if result_returns < 1:
        raise RuntimeError("could not patch swebench TestOutput returns")
    patched = patched.replace("        return TestOutput(", "        return dict(")
    patched = patched.replace("            log_dir=log_dir,", "            log_dir=str(log_dir),")

    process_old = '''                for result in results:
                    if not isinstance(result, TestOutput):
                        print(f"Result failed with error: {result}")
                        continue

                    # Save logs locally
                    log_dir = result.log_dir
                    log_dir.mkdir(parents=True, exist_ok=True)
                    with open(log_dir / "run_instance.log", "w") as f:
                        f.write(result.run_instance_log)
                    with open(log_dir / "test_output.txt", "w") as f:
                        f.write(result.test_output)
                    with open(log_dir / "patch.diff", "w") as f:
                        f.write(result.patch_diff)
                    with open(log_dir / "report.json", "w") as f:
                        try:
                            report_json = json.loads(result.report_json_str)
                            json.dump(report_json, f, indent=4)
                        except Exception:
                            # This happens if the test fails with any exception
                            print(f"{result.instance_id}: no report.json")
'''
    process_new = '''                for result in results:
                    if not isinstance(result, dict):
                        print(f"Result failed with error: {result}")
                        continue

                    # Save logs locally
                    log_dir = Path(result["log_dir"])
                    log_dir.mkdir(parents=True, exist_ok=True)
                    with open(log_dir / "run_instance.log", "w") as f:
                        f.write(result["run_instance_log"])
                    with open(log_dir / "test_output.txt", "w") as f:
                        f.write(result["test_output"])
                    with open(log_dir / "patch.diff", "w") as f:
                        f.write(result["patch_diff"])
                    with open(log_dir / "report.json", "w") as f:
                        try:
                            report_json = json.loads(result["report_json_str"])
                            json.dump(report_json, f, indent=4)
                        except Exception:
                            # This happens if the test fails with any exception
                            print(f"{result['instance_id']}: no report.json")
'''
    if process_old not in patched:
        raise RuntimeError("could not patch swebench result handling")
    patched = patched.replace(process_old, process_new, 1)
    modal_file.write_text(patched, encoding="utf-8", newline="\n")

    for name in tuple(sys.modules):
        if name == "swebench" or name.startswith("swebench."):
            sys.modules.pop(name, None)
    sys.path.insert(0, _PATCHED_TREE.name)


def main() -> None:
    _prepare_patched_package()
    import runpy

    runpy.run_module("swebench.harness.run_evaluation", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
