"""Configuration loading, target Python inspection, and ABI mode resolution."""

from __future__ import annotations

import hashlib
import importlib.machinery
import json
import re
import subprocess
import sys
import sysconfig
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_ABI_MODES = frozenset({"auto", "abi3", "abi3t", "unstable"})
STABLE_ABI_MODES = frozenset({"abi3", "abi3t"})
BUILD_WORK_DIR_NAME = ".bloodpython"

# PEP 384 abi3 wheels / Py_LIMITED_API baseline (cp310-abi3 installs on 3.10+).
ABI3_WHEEL_FLOOR: tuple[int, int] = (3, 10)
# PEP 803 abi3t first shipped in CPython 3.15 (cannot be lowered).
ABI3T_INTRODUCED: tuple[int, int] = (3, 15)


def _pep_minor_version(version: tuple[int, int]) -> str:
    return f"{version[0]}.{version[1]}"


DEFAULT_ABI3_VERSION = _pep_minor_version(ABI3_WHEEL_FLOOR)
DEFAULT_ABI3T_VERSION = _pep_minor_version(ABI3T_INTRODUCED)


def target_supports_abi3t(version_info: tuple[int, int]) -> bool:
    return version_info >= ABI3T_INTRODUCED


def abi3_limited_api_hex(target: TargetPythonInfo) -> str:
    """``Py_LIMITED_API`` hex for *target* (at least :data:`ABI3_WHEEL_FLOOR`)."""
    version = max(target.version_info, ABI3_WHEEL_FLOOR)
    return parse_abi_version_hex(_pep_minor_version(version))


_VALID_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VER_RE = re.compile(r"^(\d+)\.(\d+)$")
_PACKAGE_BLOOD = Path("package.blood")


def find_blood_package_dir(search_root: Path) -> Path | None:
    """Return the shallowest visible ``package.blood`` directory under ``search_root``."""
    root = search_root.resolve()
    if not root.is_dir():
        return None

    manifests = sorted(
        (
            path
            for path in root.rglob(_PACKAGE_BLOOD.name)
            if all(
                not part.startswith(".") for part in path.relative_to(root).parts[:-1]
            )
        ),
        key=lambda path: (len(path.parent.relative_to(root).parts), path.parent),
    )
    if not manifests:
        return None
    return manifests[0].parent


def parse_abi_version_hex(version: str) -> str:
    """Convert `'MAJOR.MINOR'` (e.g. `'3.12'`, `'3.15'`) to a C hex macro value."""
    match = _VER_RE.match(version.strip())
    if not match:
        raise ValueError(
            f"Invalid limited ABI version {version!r}; expected 'MAJOR.MINOR'"
        )
    return f"0x{int(match.group(1)):02x}{int(match.group(2)):02x}0000"


ABI3_LIMITED_API_HEX = parse_abi_version_hex(DEFAULT_ABI3_VERSION)
ABI3T_LIMITED_API_HEX = parse_abi_version_hex(DEFAULT_ABI3T_VERSION)


def dotted_module_path(qualified_name: str) -> Path:
    """Turn ``pkg.sub._native`` into a relative :class:`Path`."""
    return Path(*qualified_name.split("."))


def sanitize_symbol(name: str) -> str:
    """Convert a dotted or hyphenated name into a valid C identifier fragment."""
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name).strip("_")
    if not cleaned:
        return "blood_ext"
    return f"_{cleaned}" if cleaned[0].isdigit() else cleaned


@dataclass(frozen=True, slots=True)
class TargetPythonInfo:
    """Runtime and header metadata for the target CPython interpreter."""

    executable: Path
    version_info: tuple[int, int]
    include_dir: Path
    ext_suffix: str
    extension_suffixes: tuple[str, ...]
    gil_disabled: bool
    platform: str = sys.platform

    @property
    def version_str(self) -> str:
        return f"{self.version_info[0]}.{self.version_info[1]}"


def _target_from_probe(data: dict[str, Any], executable: Path) -> TargetPythonInfo:
    major, minor = data["version_info"]
    return TargetPythonInfo(
        executable=executable,
        version_info=(int(major), int(minor)),
        include_dir=Path(str(data["include_dir"])),
        ext_suffix=str(data["ext_suffix"]),
        extension_suffixes=tuple(str(s) for s in data["extension_suffixes"]),
        gil_disabled=bool(data["gil_disabled"]),
        platform=str(data["platform"]),
    )


def inspect_python(python_exe: Path | None = None) -> TargetPythonInfo:
    """Inspect the running interpreter (or a specified `python_exe`)."""
    if (
        python_exe is None
        or Path(python_exe).resolve() == Path(sys.executable).resolve()
    ):
        inc = sysconfig.get_path("include")
        if not inc:
            raise FileNotFoundError("Could not determine Python include directory")
        return _target_from_probe(
            {
                "version_info": [sys.version_info.major, sys.version_info.minor],
                "include_dir": inc,
                "ext_suffix": sysconfig.get_config_var("EXT_SUFFIX") or ".so",
                "extension_suffixes": list(importlib.machinery.EXTENSION_SUFFIXES),
                "gil_disabled": bool(sysconfig.get_config_var("Py_GIL_DISABLED")),
                "platform": sys.platform,
            },
            Path(sys.executable).resolve(),
        )

    probe = (
        "import importlib.machinery, json, sys, sysconfig; "
        "print(json.dumps({"
        "'version_info': [sys.version_info.major, sys.version_info.minor], "
        "'include_dir': sysconfig.get_path('include'), "
        "'ext_suffix': sysconfig.get_config_var('EXT_SUFFIX') or '.so', "
        "'extension_suffixes': list(importlib.machinery.EXTENSION_SUFFIXES), "
        "'gil_disabled': bool(sysconfig.get_config_var('Py_GIL_DISABLED')), "
        "'platform': sys.platform}))"
    )
    proc = subprocess.run(
        [str(python_exe), "-c", probe], check=True, capture_output=True, text=True
    )
    return _target_from_probe(json.loads(proc.stdout), Path(python_exe).resolve())


@dataclass(slots=True)
class ExtModule:
    """One Blood-backed extension. TOML may set ``name`` and ``root`` only."""

    name: str | None = None
    root: Path | None = None
    abi: str = "auto"  # default; integration tests may force abi3 / abi3t / unstable

    def __post_init__(self) -> None:
        if self.root is not None:
            self.root = Path(self.root)
        if self.name is not None and not all(
            _VALID_IDENT_RE.match(part) for part in self.name.split(".")
        ):
            raise ValueError(f"Invalid Python module name: {self.name!r}")
        if self.abi not in VALID_ABI_MODES:
            allowed = ", ".join(sorted(VALID_ABI_MODES))
            raise ValueError(
                f"Invalid abi mode {self.abi!r}; expected one of: {allowed}"
            )

    @property
    def module_path(self) -> Path:
        assert self.name is not None
        return dotted_module_path(self.name)

    @property
    def libname(self) -> str:
        assert self.name is not None
        return self.module_path.name

    @property
    def effective_rt_prefix(self) -> str:
        assert self.name is not None
        raw = sanitize_symbol(self.name)
        if not raw[0].isascii() or not raw[0].isalpha():
            raw = f"b_{raw}"
        digest = hashlib.sha256(self.name.encode("utf-8")).hexdigest()[:6]
        stem = raw[:21].rstrip("_")
        return f"{stem}_{digest}_rt"

    def resolve_package(self, base_dir: Path | None = None) -> Path:
        project = (base_dir or Path.cwd()).resolve()
        if self.root is not None:
            anchor = (
                self.root
                if self.root.is_absolute()
                else (project / self.root).resolve()
            )
        else:
            anchor = project

        if (anchor / _PACKAGE_BLOOD).is_file():
            return anchor
        if pkg_dir := find_blood_package_dir(anchor):
            return pkg_dir
        raise FileNotFoundError(f"no package.blood found under {anchor}")

    def extension_file_suffix(
        self,
        abi_mode: str,
        *,
        platform: str,
        ext_suffix: str,
    ) -> str:
        if abi_mode in STABLE_ABI_MODES:
            return ".pyd" if platform == "win32" else f".{abi_mode}.so"
        return ext_suffix

    def relative_ext_filename(
        self,
        abi_mode: str,
        *,
        platform: str,
        ext_suffix: str,
    ) -> str:
        suffix = self.extension_file_suffix(
            abi_mode, platform=platform, ext_suffix=ext_suffix
        )
        rel = self.module_path.parent / f"{self.module_path.name}{suffix}"
        return rel.as_posix()

    def install_path(
        self,
        output_dir: Path,
        *,
        abi_mode: str,
        ext_suffix: str,
        platform: str,
    ) -> Path:
        rel = self.relative_ext_filename(
            abi_mode,
            platform=platform,
            ext_suffix=ext_suffix,
        )
        return output_dir / rel

    def stub_path(self, output_dir: Path) -> Path:
        return output_dir / self.module_path.with_suffix(".pyi")


@dataclass(frozen=True, slots=True)
class AbiResolution:
    """Chosen CPython ABI for an extension against a target interpreter."""

    mode: str
    macro_hex: str | None = None
    fallback_reason: str | None = None

    def __iter__(self):
        return iter((self.mode, self.macro_hex, self.fallback_reason))

    def __eq__(self, other: object) -> bool:
        if isinstance(other, tuple) and len(other) == 3:
            return (self.mode, self.macro_hex, self.fallback_reason) == other
        return NotImplemented


def _abi_unstable_or_raise(reason: str, *, unstable_fallback: bool) -> AbiResolution:
    if unstable_fallback:
        return AbiResolution("unstable", fallback_reason=reason)
    raise ValueError(reason)


def resolve_abi_mode(
    ext: ExtModule,
    target: TargetPythonInfo,
    *,
    unstable_fallback: bool = True,
) -> AbiResolution:
    """Resolve stable/unstable ABI settings for ``ext`` against ``target``."""
    if ext.abi == "unstable":
        return AbiResolution("unstable")

    abi3t_min = _pep_minor_version(ABI3T_INTRODUCED)
    has_abi3t = target_supports_abi3t(target.version_info)

    if ext.abi == "abi3t":
        if has_abi3t:
            return AbiResolution("abi3t", macro_hex=ABI3T_LIMITED_API_HEX)
        if not target.gil_disabled and unstable_fallback:
            return AbiResolution(
                "abi3",
                macro_hex=abi3_limited_api_hex(target),
                fallback_reason=(
                    f"Python {target.version_str} predates abi3t ({abi3t_min}+); "
                    "falling back to abi3"
                ),
            )
        return _abi_unstable_or_raise(
            f"Python {target.version_str} does not support abi3t "
            f"(requires {abi3t_min}+); falling back to unstable CPython API",
            unstable_fallback=unstable_fallback,
        )

    if target.gil_disabled:
        if has_abi3t:
            reason = (
                None
                if ext.abi == "auto"
                else (
                    f"free-threaded Python {target.version_str} uses abi3t; "
                    "upgrading from abi3"
                )
            )
            return AbiResolution(
                "abi3t", macro_hex=ABI3T_LIMITED_API_HEX, fallback_reason=reason
            )
        return _abi_unstable_or_raise(
            f"free-threaded Python {target.version_str} predates abi3t "
            f"(PEP 803, {abi3t_min}+); falling back to unstable CPython API",
            unstable_fallback=unstable_fallback,
        )

    if ext.abi == "auto" and has_abi3t:
        return AbiResolution("abi3t", macro_hex=ABI3T_LIMITED_API_HEX)

    return AbiResolution("abi3", macro_hex=abi3_limited_api_hex(target))


@dataclass(slots=True)
class BloodPythonConfig:
    """Project-level `[tool.bloodpython]` configuration."""

    project_root: Path
    default_ext_stem: str = "blood_ext"
    ext_modules: list[ExtModule] = field(default_factory=list)

    def build_work_dir(self) -> Path:
        return (self.project_root / BUILD_WORK_DIR_NAME).resolve()


def _str_opt(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"'{key}' must be a string")
    return value


_EXT_MODULE_KEYS = frozenset({"name", "root"})


def _reject_unknown_keys(
    raw: dict[str, Any], allowed: frozenset[str], label: str
) -> None:
    extra = raw.keys() - allowed
    if extra:
        raise ValueError(f"unsupported {label} keys: {', '.join(sorted(extra))}")


def _parse_ext_module(raw: dict[str, Any]) -> ExtModule:
    _reject_unknown_keys(raw, _EXT_MODULE_KEYS, "ext_module")
    name = _str_opt(raw, "name")
    root = _str_opt(raw, "root")
    return ExtModule(
        name=name,
        root=Path(root) if root is not None else None,
    )


def load_config(
    pyproject_path: Path,
    *,
    implicit_ext: bool = False,
) -> BloodPythonConfig:
    """Load `[tool.bloodpython]` from ``pyproject_path``.

    Only ``[[tool.bloodpython.ext_module]].name`` and ``.root`` are read.
    Plugins pass ``implicit_ext=True`` for a default extension when omitted.
    """
    path = pyproject_path.resolve()
    with path.open("rb") as fh:
        data = tomllib.load(fh)

    tool = data.get("tool", {})
    section = tool.get("bloodpython")
    if not isinstance(section, dict):
        section = {}

    raw_exts = section.get("ext_module")
    if raw_exts is not None:
        if not isinstance(raw_exts, list) or not all(
            isinstance(item, dict) for item in raw_exts
        ):
            raise ValueError("[[tool.bloodpython.ext_module]] must be a list of tables")
        ext_modules = (
            [_parse_ext_module(item) for item in raw_exts]
            if raw_exts
            else [ExtModule()]
        )
    elif implicit_ext:
        ext_modules = [ExtModule()]
    else:
        ext_modules = []

    project_root = path.parent
    default_ext_stem = sanitize_symbol(
        (data.get("project", {}) or {}).get("name", "blood_ext")
    )
    for ext in ext_modules:
        if ext.root is None:
            ext.root = project_root

    _reject_unknown_keys(section, frozenset({"ext_module"}), "[tool.bloodpython]")

    return BloodPythonConfig(
        project_root=project_root,
        default_ext_stem=default_ext_stem,
        ext_modules=ext_modules,
    )


def finalize_ext_modules(config: BloodPythonConfig) -> None:
    """Resolve unset extension module names from ``[project].name``."""
    for ext in config.ext_modules:
        if ext.name is None:
            ext.name = f"{config.default_ext_stem}._native"
