"""Wheel layout helpers shared by Hatchling and Setuptools integrations."""

from __future__ import annotations

import sysconfig
from dataclasses import dataclass
from pathlib import Path

from bloodpython._config import (
    DEFAULT_ABI3_VERSION,
    DEFAULT_ABI3T_VERSION,
    STABLE_ABI_MODES,
    TargetPythonInfo,
    dotted_module_path,
)


def _cp_wheel_abi_tag(version: str) -> str:
    major, minor = version.split(".", maxsplit=1)
    return f"{major}{minor}"


def compute_wheel_tag(
    target: TargetPythonInfo,
    abi_modes: set[str] | frozenset[str],
    *,
    min_abi3_version: str,
    min_abi3t_version: str,
    platform_tag: str | None = None,
) -> str:
    """Compute a PEP 425 / PEP 803 wheel tag for the given ABI modes."""
    plat = platform_tag or sysconfig.get_platform().replace("-", "_").replace(".", "_")

    if abi_modes == frozenset({"abi3t"}):
        return f"cp{_cp_wheel_abi_tag(min_abi3t_version)}-abi3.abi3t-{plat}"
    if abi_modes and abi_modes <= STABLE_ABI_MODES and not target.gil_disabled:
        return f"cp{_cp_wheel_abi_tag(min_abi3_version)}-abi3-{plat}"

    maj, minor = target.version_info
    ft = "t" if target.gil_disabled else ""
    return f"cp{maj}{minor}-cp{maj}{minor}{ft}-{plat}"


def wheel_tag(
    target: TargetPythonInfo,
    abi_modes: set[str] | frozenset[str],
    *,
    platform_tag: str | None = None,
) -> str:
    return compute_wheel_tag(
        target,
        abi_modes,
        min_abi3_version=DEFAULT_ABI3_VERSION,
        min_abi3t_version=DEFAULT_ABI3T_VERSION,
        platform_tag=platform_tag,
    )


@dataclass(frozen=True, slots=True)
class BuildResult:
    """Paths produced when building one extension module."""

    module_name: str
    ext_path: Path
    stub_path: Path | None
    abi_mode: str


def package_install_dir(project_root: Path) -> Path:
    """Directory where built``.so`` /``.pyi`` files are placed (src-layout aware)."""
    root = project_root.resolve()
    src = root / "src"
    return src if src.is_dir() else root


def wheel_force_include(results: list[BuildResult]) -> dict[str, str]:
    """Map built artifact paths to wheel-relative paths for Hatch ``force_include``."""
    mapping: dict[str, str] = {}
    for result in results:
        pkg_rel = dotted_module_path(result.module_name).parent
        mapping[str(result.ext_path)] = (pkg_rel / result.ext_path.name).as_posix()
        stub = result.stub_path
        if stub is not None and stub.is_file():
            mapping[str(stub)] = (pkg_rel / stub.name).as_posix()
    return mapping
