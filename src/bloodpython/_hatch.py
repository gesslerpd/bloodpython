"""Hatchling build hook (Hatch imports this module via the ``hatch`` entry point)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface
from hatchling.plugin import hookimpl

from bloodpython._build import BloodProject
from bloodpython._packaging import package_install_dir, wheel_force_include


class BloodPythonBuildHook(BuildHookInterface[dict[str, Any]]):
    PLUGIN_NAME = "bloodpython"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name != "wheel":
            return

        root = Path(self.root).resolve()
        project = BloodProject.from_pyproject(
            root / "pyproject.toml", implicit_ext=True
        )
        if not project.config.ext_modules:
            return

        results = project.build_all(output_dir=package_install_dir(root))

        build_data["pure_python"] = False
        build_data["tag"] = project.wheel_tag_for(results)

        force_include = build_data.setdefault("force_include", {})
        force_include.update(wheel_force_include(results))


@hookimpl
def hatch_register_build_hook() -> type[BloodPythonBuildHook]:
    return BloodPythonBuildHook
