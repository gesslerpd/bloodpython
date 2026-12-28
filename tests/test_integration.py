from __future__ import annotations

import importlib.util
import subprocess
import sys
import types
from pathlib import Path

import pytest
from helpers import BLOOD_PKG

from bloodpython._build import BloodProject
from bloodpython._config import ABI3T_INTRODUCED, BloodPythonConfig, ExtModule
from bloodpython._toolchain import BloodBuildError, find_blood, find_cc

_UV_PYTHON_DIR = Path.home() / ".local" / "share" / "uv" / "python"
_FREETHREADED_315 = (
    _UV_PYTHON_DIR / "cpython-3.15+freethreaded-linux-x86_64-gnu" / "bin" / "python3"
)
_REGULAR_312 = _UV_PYTHON_DIR / "cpython-3.12-linux-x86_64-gnu" / "bin" / "python3"
_REGULAR_315 = _UV_PYTHON_DIR / "cpython-3.15-linux-x86_64-gnu" / "bin" / "python3"


def _has_blood_toolchain() -> bool:
    try:
        find_blood()
        find_cc()
    except BloodBuildError:
        return False
    return True


def _load_ext(module_name: str, ext_path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, ext_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _project(tmp_path: Path) -> BloodProject:
    return BloodProject(BloodPythonConfig(project_root=tmp_path))


def _out_dir(tmp_path: Path) -> Path:
    return tmp_path / "out"


@pytest.mark.skipif(
    not _has_blood_toolchain(), reason="blood compiler or Clang not available"
)
def test_build_and_call_example_extension(tmp_path: Path) -> None:
    ext = ExtModule(name="bp_test_native", root=BLOOD_PKG)
    result = _project(tmp_path).build_one(ext, output_dir=_out_dir(tmp_path))

    assert result.ext_path.is_file()
    if sys.version_info >= ABI3T_INTRODUCED:
        assert result.abi_mode == "abi3t"
        assert result.ext_path.name.endswith(".abi3t.so") or sys.platform == "win32"
    else:
        assert result.abi_mode in {"abi3", "unstable"}

    stub_text = result.stub_path.read_text(encoding="utf-8")
    assert "def add(a: int, b: int, /) -> int: ..." in stub_text
    assert "def sum_u8(data: Buffer, /) -> int: ..." in stub_text

    mod = _load_ext(ext.name, result.ext_path)
    assert mod.add(19, 23) == 42
    assert mod.sum_u8(b"\x01\x02\x03\x04") == 10
    assert mod.sum_u8(b"") == 0

    with pytest.raises(OverflowError):
        mod.add(1 << 80, 1)


@pytest.mark.skipif(
    not _has_blood_toolchain(), reason="blood compiler or Clang not available"
)
def test_multiple_extensions_coexist_in_one_process(tmp_path: Path) -> None:
    pkg_a = tmp_path / "ext_a"
    pkg_b = tmp_path / "ext_b"
    for pkg, sym, val in (("ext_a", "val_a", 101), ("ext_b", "val_b", 202)):
        d = tmp_path / pkg
        d.mkdir()
        (d / "package.blood").write_text(
            f'Package {{\n    name: "{pkg}"\n    ffi: Ffi {{ symbols: ["{sym}"] }}\n}}\n'
        )
        (d / "lib.blood").write_text(
            f'@export("{sym}")\npub fn {sym}() -> i64 {{ {val} }}\n'
        )

    project = _project(tmp_path)
    out = _out_dir(tmp_path)
    res_a = project.build_one(
        ExtModule(name="bp_coexist_a", root=pkg_a), output_dir=out
    )
    res_b = project.build_one(
        ExtModule(name="bp_coexist_b", root=pkg_b), output_dir=out
    )

    assert _load_ext("bp_coexist_a", res_a.ext_path).val_a() == 101
    assert _load_ext("bp_coexist_b", res_b.ext_path).val_b() == 202


@pytest.mark.skipif(
    not _has_blood_toolchain()
    or not _REGULAR_315.is_file()
    or not _FREETHREADED_315.is_file(),
    reason="blood toolchain or Python 3.15 / 3.15t not available",
)
def test_abi3t_on_regular_and_freethreaded_python(tmp_path: Path) -> None:
    ext = ExtModule(name="bp_abi3t_shared", root=BLOOD_PKG, abi="abi3t")
    out = _out_dir(tmp_path)
    result = _project(tmp_path).build_one(ext, output_dir=out, python_exe=_REGULAR_315)
    assert result.abi_mode == "abi3t"
    assert result.ext_path.name.endswith(".abi3t.so")

    regular_script = (
        "import sys\n"
        f"sys.path.insert(0, {str(out)!r})\n"
        "import bp_abi3t_shared as m\n"
        "assert m.add(10, 32) == 42\n"
        "print('regular-ok')\n"
    )
    proc_regular = subprocess.run(
        [str(_REGULAR_315), "-c", regular_script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc_regular.returncode == 0, proc_regular.stderr
    assert "regular-ok" in proc_regular.stdout

    script = (
        "import concurrent.futures, sys\n"
        f"sys.path.insert(0, {str(out)!r})\n"
        "import bp_abi3t_shared as m\n"
        "assert sys._is_gil_enabled() is False\n"
        "with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:\n"
        "    results = list(ex.map(lambda i: m.add(i, i * 2), range(100)))\n"
        "assert results == [i * 3 for i in range(100)]\n"
        "print('freethreaded-ok')\n"
    )
    proc = subprocess.run(
        [str(_FREETHREADED_315), "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "freethreaded-ok" in proc.stdout


@pytest.mark.skipif(
    not _has_blood_toolchain() or not _REGULAR_312.is_file(),
    reason="blood toolchain or Python 3.12 not available",
)
def test_abi3_on_python_312(tmp_path: Path) -> None:
    ext = ExtModule(name="bp_abi3_312", root=BLOOD_PKG, abi="abi3")
    result = _project(tmp_path).build_one(
        ext,
        output_dir=_out_dir(tmp_path),
        python_exe=_REGULAR_312,
    )
    assert result.abi_mode == "abi3"
    assert result.ext_path.name.endswith(".abi3.so")

    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(result.ext_path.parent)!r})\n"
        "import bp_abi3_312 as m\n"
        "assert m.add(7, 8) == 15\n"
    )
    proc = subprocess.run(
        [str(_REGULAR_312), "-c", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(
    not _has_blood_toolchain(), reason="blood compiler or Clang not available"
)
def test_unstable_abi(tmp_path: Path) -> None:
    ext = ExtModule(name="bp_unstable", root=BLOOD_PKG, abi="unstable")
    result = _project(tmp_path).build_one(ext, output_dir=_out_dir(tmp_path))
    assert result.abi_mode == "unstable"
    assert not result.ext_path.name.endswith((".abi3.so", ".abi3t.so"))
    assert _load_ext(ext.name, result.ext_path).add(20, 22) == 42
