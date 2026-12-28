"""Smoke-test example packages: build wheels and run ``python -m …`` from a clean venv."""

from __future__ import annotations

import shutil
import subprocess
import venv
from pathlib import Path

import pytest

from bloodpython._toolchain import BloodBuildError, find_blood, find_cc

REPO_ROOT = Path(__file__).resolve().parents[1]
_EXAMPLES = (
    ("blood_hatchling", "blood_hatchling"),
    ("blood_setuptools", "blood_setuptools"),
)
_IGNORE = shutil.ignore_patterns(
    "dist",
    "build",
    ".bloodpython",
    "__pycache__",
    "*.egg-info",
    "_native*.so",
    "_native*.pyd",
    "_native.pyi",
    ".venv*",
)


def _has_blood_toolchain() -> bool:
    try:
        find_blood()
        find_cc()
    except BloodBuildError:
        return False
    return True


def _copy_example(tmp_path: Path, dirname: str) -> Path:
    dst = tmp_path / dirname
    shutil.copytree(REPO_ROOT / "examples" / dirname, dst, ignore=_IGNORE)
    return dst


@pytest.mark.skipif(
    not _has_blood_toolchain(),
    reason="blood compiler or Clang not available",
)
@pytest.mark.parametrize(("dirname", "module"), _EXAMPLES)
def test_example_wheel_and_python_m(tmp_path: Path, dirname: str, module: str) -> None:
    project = _copy_example(tmp_path, dirname)
    subprocess.run(
        ["uv", "build", "--wheel", "--no-build-isolation"],
        cwd=project,
        check=True,
        capture_output=True,
        text=True,
    )
    wheels = list((project / "dist").glob("*.whl"))
    assert len(wheels) == 1
    wheel = wheels[0]

    venv_dir = tmp_path / f"{module}-venv"
    venv.EnvBuilder(with_pip=True).create(venv_dir)
    py = venv_dir / "bin" / "python"
    subprocess.run(
        [str(py), "-m", "pip", "install", str(wheel)],
        check=True,
        capture_output=True,
        text=True,
    )

    proc = subprocess.run(
        [str(py), "-m", module],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "add(19, 23) = 42" in proc.stdout
    assert "528" in proc.stdout
