"""Setuptools ``build_ext`` / ``bdist_wheel`` integration (setuptools soft-dep)."""

from __future__ import annotations

import shutil
from pathlib import Path

from setuptools import Distribution, Extension
from setuptools.command.build_ext import build_ext as _build_ext

from bloodpython._build import BloodProject
from bloodpython._config import resolve_abi_mode
from bloodpython._packaging import wheel_tag

try:
    from setuptools.command.bdist_wheel import bdist_wheel as _BdistWheel
except ImportError:
    _BdistWheel = None


def _project(dist: Distribution) -> BloodProject:
    project = getattr(dist, "bloodpython", None)
    if project is None:
        msg = "bloodpython project is missing on Distribution"
        raise AttributeError(msg)
    return project


def _copy_artifact(src: Path, dest: Path) -> None:
    if src.resolve() == dest.resolve():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)


class BloodBuildExt(_build_ext):
    def get_ext_filename(self, ext_name: str) -> str:
        project = _project(self.distribution)
        ext_cfg = project.ext_for(ext_name)
        if ext_cfg is None:
            return super().get_ext_filename(ext_name)
        target = project.target()
        abi = resolve_abi_mode(ext_cfg, target)
        rel = ext_cfg.relative_ext_filename(
            abi.mode,
            platform=target.platform,
            ext_suffix=target.ext_suffix,
        )
        # Setuptools passes the leaf module name and joins package dirs itself.
        return Path(rel).name

    def build_extension(self, ext: Extension) -> None:
        project = _project(self.distribution)
        ext_cfg = project.ext_for(ext.name)
        if ext_cfg is None:
            super().build_extension(ext)
            return

        result = project.build_one(ext_cfg, output_dir=Path(self.build_lib))
        dest = Path(self.get_ext_fullpath(ext.name))
        _copy_artifact(result.ext_path, dest)
        if result.stub_path is not None and result.stub_path.is_file():
            _copy_artifact(result.stub_path, dest.parent / result.stub_path.name)


if _BdistWheel is not None:

    class BloodBdistWheel(_BdistWheel):
        def get_tag(self) -> tuple[str, str, str]:
            project = _project(self.distribution)
            tag = wheel_tag(project.target(), project.resolved_abi_modes())
            return tuple(tag.split("-", maxsplit=2))

else:
    BloodBdistWheel = None  # type: ignore[misc, assignment]


def apply(dist: Distribution) -> None:
    pyproject = Path.cwd() / "pyproject.toml"
    if not pyproject.is_file():
        return

    project = BloodProject.from_pyproject(pyproject, implicit_ext=True)
    if not project.config.ext_modules:
        return

    dist.bloodpython = project
    target = project.target()

    existing = {ext.name for ext in (dist.ext_modules or [])}
    extensions = list(dist.ext_modules or [])
    for ext_cfg in project.config.ext_modules:
        if ext_cfg.name in existing:
            continue
        abi = resolve_abi_mode(ext_cfg, target)
        extensions.append(
            Extension(
                name=ext_cfg.name,
                sources=[],
                py_limited_api=abi.mode != "unstable",
            )
        )
    dist.ext_modules = extensions

    dist.cmdclass["build_ext"] = BloodBuildExt
    if BloodBdistWheel is not None:
        dist.cmdclass["bdist_wheel"] = BloodBdistWheel
