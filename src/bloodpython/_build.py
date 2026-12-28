"""Build pipeline: Blood package -> staticlib + header -> CPython extension."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

from bloodpython._codegen import (
    BoundFunction,
    filter_and_bind_functions,
    generate_c_wrapper,
    generate_stub,
)
from bloodpython._config import (
    BloodPythonConfig,
    ExtModule,
    TargetPythonInfo,
    finalize_ext_modules,
    inspect_python,
    load_config,
    resolve_abi_mode,
    sanitize_symbol,
)
from bloodpython._header import parse_header
from bloodpython._packaging import BuildResult, wheel_tag
from bloodpython._toolchain import (
    BloodBuildError,
    blood_env,
    find_blood,
    find_cc,
    run_command,
)

_LINKER_FLAGS: dict[str, tuple[str, ...]] = {
    "darwin": ("-Wl,-undefined,dynamic_lookup", "-pthread", "-lm"),
}
_LINUX_LINKER_FLAGS = ("-Wl,--exclude-libs,ALL", "-pthread", "-lm", "-ldl")


def _extension_lookup(modules: list[ExtModule]) -> dict[str, ExtModule]:
    by_name = {ext.name: ext for ext in modules}
    by_leaf = {name.rsplit(".", maxsplit=1)[-1]: ext for name, ext in by_name.items()}
    return {**by_leaf, **by_name}


@dataclass(frozen=True, slots=True)
class ShimCompileJob:
    """Inputs for compiling and linking the generated CPython shim."""

    ext: ExtModule
    target: TargetPythonInfo
    resolved_cc: Path
    env: dict[str, str]
    work_dir: Path
    target_root: Path
    header_path: Path
    wrapper_path: Path
    lib_path: Path
    bound: list[BoundFunction]
    rt_prefix: str
    abi_mode: str
    abi_version_hex: str | None


@dataclass(slots=True)
class BloodProject:
    """Encapsulates config, toolchain discovery, and extension builds for one project."""

    config: BloodPythonConfig
    _blood_exe: Path | None = field(default=None, repr=False)
    _cc: Path | None = field(default=None, repr=False)
    _targets: dict[Path | None, TargetPythonInfo] = field(
        default_factory=dict, repr=False
    )
    _ext_lookup: dict[str, ExtModule] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        finalize_ext_modules(self.config)

    @classmethod
    def from_pyproject(
        cls, pyproject: Path, *, implicit_ext: bool = False
    ) -> BloodProject:
        return cls(load_config(pyproject, implicit_ext=implicit_ext))

    def _blood(self) -> Path:
        if self._blood_exe is None:
            self._blood_exe = find_blood()
        return self._blood_exe

    def _compiler(self) -> Path:
        if self._cc is None:
            self._cc = find_cc()
        return self._cc

    def target(self, python_exe: Path | None = None) -> TargetPythonInfo:
        key = python_exe.resolve() if python_exe is not None else None
        return self._targets.setdefault(key, inspect_python(python_exe))

    def build_all(
        self,
        *,
        output_dir: Path | None = None,
        python_exe: Path | None = None,
    ) -> list[BuildResult]:
        if not self.config.ext_modules:
            return []
        blood = self._blood()
        cc = self._compiler()
        return [
            self.build_one(
                ext,
                output_dir=output_dir,
                blood_exe=blood,
                cc=cc,
                python_exe=python_exe,
            )
            for ext in self.config.ext_modules
        ]

    def build_one(
        self,
        ext: ExtModule,
        *,
        output_dir: Path | None = None,
        blood_exe: Path | None = None,
        cc: Path | None = None,
        python_exe: Path | None = None,
    ) -> BuildResult:
        return _build_extension(
            ext,
            self.config,
            output_dir=output_dir,
            blood_exe=blood_exe or self._blood(),
            cc=cc or self._compiler(),
            target=self.target(python_exe),
        )

    def wheel_tag_for(
        self,
        results: list[BuildResult],
        *,
        python_exe: Path | None = None,
        platform_tag: str | None = None,
    ) -> str:
        return wheel_tag(
            self.target(python_exe),
            frozenset(result.abi_mode for result in results),
            platform_tag=platform_tag,
        )

    def ext_for(self, qualified_name: str) -> ExtModule | None:
        if self._ext_lookup is None:
            self._ext_lookup = _extension_lookup(self.config.ext_modules)
        return self._ext_lookup.get(qualified_name)

    def resolved_abi_modes(self, python_exe: Path | None = None) -> frozenset[str]:
        target = self.target(python_exe)
        return frozenset(
            resolve_abi_mode(ext, target).mode for ext in self.config.ext_modules
        )


def _linker_flags(_ext: ExtModule, platform: str) -> tuple[str, ...]:
    if platform.startswith("linux"):
        return _LINUX_LINKER_FLAGS
    return _LINKER_FLAGS.get(platform, ())


def _staticlib_filename(rt_prefix: str) -> str:
    if sys.platform == "win32":
        return f"{rt_prefix}.lib"
    return f"lib{rt_prefix}.a"


def _compile_shim(job: ShimCompileJob) -> Path:
    wrapper_source = generate_c_wrapper(
        module_name=job.ext.name,
        header_include=job.header_path.name,
        bound_functions=job.bound,
        rt_prefix=job.rt_prefix,
        abi_mode=job.abi_mode,
        abi_version_hex=job.abi_version_hex,
    )
    job.wrapper_path.write_text(wrapper_source, encoding="utf-8")

    ext_path = job.ext.install_path(
        job.target_root,
        abi_mode=job.abi_mode,
        platform=job.target.platform,
        ext_suffix=job.target.ext_suffix,
    )
    ext_path.parent.mkdir(parents=True, exist_ok=True)

    cc_cmd = [
        str(job.resolved_cc),
        "-std=c11",
        "-shared",
        "-fPIC",
        "-O2",
        "-Wall",
        "-Wextra",
        f"-I{job.target.include_dir}",
        f"-I{job.work_dir}",
        str(job.wrapper_path),
        str(job.lib_path),
        *_linker_flags(job.ext, job.target.platform),
        "-o",
        str(ext_path),
    ]
    run_command(
        cc_cmd,
        cwd=job.work_dir,
        env=job.env,
        label=f"link {job.ext.name} ({job.abi_mode})",
    )
    return ext_path


def _build_extension(
    ext: ExtModule,
    config: BloodPythonConfig,
    *,
    output_dir: Path | None = None,
    blood_exe: Path,
    cc: Path,
    target: TargetPythonInfo,
    unstable_fallback: bool = True,
) -> BuildResult:
    if not (target.include_dir / "Python.h").is_file():
        raise FileNotFoundError(f"Could not locate Python.h in {target.include_dir}")

    env = blood_env(cc)

    pkg_dir = ext.resolve_package(config.project_root)
    work_dir = config.build_work_dir() / sanitize_symbol(ext.name)
    work_dir.mkdir(parents=True, exist_ok=True)

    rt_prefix = ext.effective_rt_prefix
    lib_path = work_dir / _staticlib_filename(rt_prefix)
    header_path = work_dir / f"{sanitize_symbol(ext.libname)}.h"
    wrapper_path = work_dir / f"{sanitize_symbol(ext.libname)}_py.c"

    blood_cmd = [
        str(blood_exe),
        "build",
        ".",
        "--emit",
        "staticlib",
        "--emit-header",
        str(header_path),
        "--rt-prefix",
        rt_prefix,
        "-o",
        str(lib_path),
        "--release",
    ]
    run_command(blood_cmd, cwd=pkg_dir, env=env, label=f"blood build {pkg_dir.name}")

    parsed = parse_header(header_path)
    bound = filter_and_bind_functions(parsed.functions)

    abi = resolve_abi_mode(ext, target, unstable_fallback=unstable_fallback)
    abi_mode = abi.mode
    abi_version_hex = abi.macro_hex
    target_root = (output_dir or config.project_root).resolve()
    effective_prefix = parsed.rt_prefix or rt_prefix

    shim = ShimCompileJob(
        ext=ext,
        target=target,
        resolved_cc=cc,
        env=env,
        work_dir=work_dir,
        target_root=target_root,
        header_path=header_path,
        wrapper_path=wrapper_path,
        lib_path=lib_path,
        bound=bound,
        rt_prefix=effective_prefix,
        abi_mode=abi_mode,
        abi_version_hex=abi_version_hex,
    )
    try:
        ext_path = _compile_shim(shim)
    except BloodBuildError:
        if abi_mode == "unstable" or not unstable_fallback:
            raise
        abi_mode = "unstable"
        ext_path = _compile_shim(
            replace(shim, abi_mode="unstable", abi_version_hex=None)
        )

    stub_path = ext.stub_path(target_root)
    stub_path.parent.mkdir(parents=True, exist_ok=True)
    stub_path.write_text(generate_stub(bound, module_name=ext.name), encoding="utf-8")

    return BuildResult(
        module_name=ext.name,
        ext_path=ext_path,
        stub_path=stub_path,
        abi_mode=abi_mode,
    )
