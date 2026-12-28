"""Discovery and execution helpers for the Blood compiler and Clang."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from functools import cache
from pathlib import Path

_CLANG_VERSION_RE = re.compile(r"clang version\s+(\d+)")
_MIN_CLANG_MAJOR = 16
_CLANG_NAMES = (
    "clang",
    "clang-21",
    "clang-20",
    "clang-19",
    "clang-18",
    "clang-17",
    "clang-16",
)
_BLOOD_SEARCH_PATHS = (
    ".blood/bin/blood",
    ".local/blood/blood",
    ".local/bin/blood",
)


class BloodBuildError(RuntimeError):
    """Raised when a Blood compiler or C compiler command fails."""


def _first_executable(candidates: list[Path]) -> Path | None:
    for path in candidates:
        expanded = path.expanduser()
        if expanded.is_file() and os.access(expanded, os.X_OK):
            return expanded.resolve()
    return None


@cache
def _parse_clang_major(cc: Path) -> int | None:
    try:
        proc = subprocess.run(
            [str(cc), "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = f"{proc.stdout}\n{proc.stderr}"
    match = _CLANG_VERSION_RE.search(output)
    if not match:
        return None
    return int(match.group(1))


def _blood_candidates() -> list[Path]:
    home = Path.home()
    paths: list[Path] = []
    for value in (os.environ.get("BLOOD_EXE"), shutil.which("blood")):
        if value:
            paths.append(Path(value))
    paths.extend(home / rel for rel in _BLOOD_SEARCH_PATHS)
    return paths


def find_blood() -> Path:
    """Locate the `blood` compiler executable."""
    if found := _first_executable(_blood_candidates()):
        return found
    raise BloodBuildError(
        "Could not find `blood` executable. Install Blood from "
        "https://github.com/anomalyco/blood or set `BLOOD_EXE`."
    )


def _pick_clang() -> Path | None:
    best_major = -1
    best_path: Path | None = None
    fallback: Path | None = None

    for name in _CLANG_NAMES:
        found = shutil.which(name)
        if not found:
            continue
        path = Path(found).resolve()
        major = _parse_clang_major(path)
        if major is not None and major >= _MIN_CLANG_MAJOR and major > best_major:
            best_major = major
            best_path = path
        elif fallback is None:
            fallback = path

    return best_path or fallback


def find_cc() -> Path:
    """Locate a C compiler suitable for Blood (Clang 16+ preferred)."""
    env_cc = os.environ.get("BLOOD_CC")
    if env_cc:
        resolved = Path(shutil.which(env_cc) or env_cc)
        if found := _first_executable([resolved]):
            return found
        raise BloodBuildError(
            f"Configured C compiler not found or not executable: {env_cc}"
        )

    if picked := _pick_clang():
        return picked

    generic_cc = shutil.which("cc")
    if generic_cc:
        return Path(generic_cc).resolve()

    raise BloodBuildError(
        "Could not find a C compiler. Blood requires Clang 16+ (set BLOOD_CC or `cc`)."
    )


def blood_env(cc: Path | None = None) -> dict[str, str]:
    """Build a subprocess environment with BLOOD_CC set when available."""
    env = os.environ.copy()
    if cc is not None:
        env["BLOOD_CC"] = str(cc)
    elif "BLOOD_CC" not in env:
        try:
            env["BLOOD_CC"] = str(find_cc())
        except BloodBuildError:
            pass
    return env


def run_command(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    label: str = "command",
) -> subprocess.CompletedProcess[str]:
    """Run a build command and raise BloodBuildError with full output on failure."""
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        parts = (proc.stdout.strip(), proc.stderr.strip())
        details = "\n".join(part for part in parts if part)
        raise BloodBuildError(
            f"{label} failed with exit code {proc.returncode}:\n$ {' '.join(cmd)}\n{details}"
        )
    return proc
