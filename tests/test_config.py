from pathlib import Path

import pytest
from helpers import target_python

from bloodpython._config import (
    ABI3_LIMITED_API_HEX,
    ABI3_WHEEL_FLOOR,
    ABI3T_LIMITED_API_HEX,
    ExtModule,
    abi3_limited_api_hex,
    finalize_ext_modules,
    find_blood_package_dir,
    load_config,
    parse_abi_version_hex,
    resolve_abi_mode,
    sanitize_symbol,
)


def test_parse_abi_version_hex() -> None:
    major, minor = ABI3_WHEEL_FLOOR
    assert parse_abi_version_hex(f"{major}.{minor}") == ABI3_LIMITED_API_HEX
    assert parse_abi_version_hex("3.15") == ABI3T_LIMITED_API_HEX
    with pytest.raises(ValueError, match="Invalid limited ABI version"):
        parse_abi_version_hex("3.12.1")


def test_resolve_abi_mode_matrix() -> None:
    auto_ext = ExtModule(name="demo", root=Path("."))

    assert resolve_abi_mode(auto_ext, target_python((3, 15), gil_disabled=False)) == (
        "abi3t",
        ABI3T_LIMITED_API_HEX,
        None,
    )
    assert resolve_abi_mode(auto_ext, target_python((3, 15), gil_disabled=True)) == (
        "abi3t",
        ABI3T_LIMITED_API_HEX,
        None,
    )
    t12 = target_python((3, 12), gil_disabled=False)
    assert resolve_abi_mode(auto_ext, t12) == (
        "abi3",
        abi3_limited_api_hex(t12),
        None,
    )

    mode, macro, reason = resolve_abi_mode(
        auto_ext, target_python((3, 14), gil_disabled=True)
    )
    assert mode == "unstable"
    assert macro is None
    assert reason is not None and "predates abi3t" in reason

    strict_ext = ExtModule(name="demo", root=Path("."))
    with pytest.raises(ValueError, match="predates abi3t"):
        resolve_abi_mode(
            strict_ext,
            target_python((3, 13), gil_disabled=True),
            unstable_fallback=False,
        )

    abi3_ext = ExtModule(name="demo", root=Path("."), abi="abi3")
    mode, macro, reason = resolve_abi_mode(
        abi3_ext, target_python((3, 15), gil_disabled=True)
    )
    assert mode == "abi3t"
    assert macro == ABI3T_LIMITED_API_HEX
    assert reason is not None

    unstable_ext = ExtModule(name="demo", root=Path("."), abi="unstable")
    assert resolve_abi_mode(
        unstable_ext, target_python((3, 15), gil_disabled=True)
    ) == (
        "unstable",
        None,
        None,
    )


def test_sanitize_symbol() -> None:
    assert sanitize_symbol("pkg._native") == "pkg__native"
    assert sanitize_symbol("123-ext") == "_123_ext"
    assert sanitize_symbol("...") == "blood_ext"


def test_ext_module_defaults_and_paths() -> None:
    ext = ExtModule(name="pkg.sub._native", root=Path("blood/native"))
    assert ext.libname == "_native"
    prefix = ext.effective_rt_prefix
    assert len(prefix) <= 32
    assert prefix[0].isascii() and prefix[0].isalpha()
    assert prefix.endswith("_rt")
    out = Path("/tmp/out")
    assert ext.stub_path(out) == Path("/tmp/out/pkg/sub/_native.pyi")


def test_ext_module_validation() -> None:
    with pytest.raises(ValueError, match="Invalid Python module name"):
        ExtModule(name="not-valid", root=Path("."))


def test_load_config_rejects_unknown_keys(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.bloodpython]\nbuild_dir = ".cache"\n'
    )
    with pytest.raises(ValueError, match="unsupported \\[tool.bloodpython\\] keys"):
        load_config(tmp_path / "pyproject.toml", implicit_ext=True)

    (tmp_path / "pyproject.toml").write_text(
        "[[tool.bloodpython.ext_module]]\nabi = 'abi3'\n"
    )
    with pytest.raises(ValueError, match="unsupported ext_module keys"):
        load_config(tmp_path / "pyproject.toml", implicit_ext=True)


def test_load_config(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        """
[[tool.bloodpython.ext_module]]
name = "demo_ext"
root = "ext"
""".strip()
    )
    cfg = load_config(pyproject, implicit_ext=True)
    assert cfg.project_root == tmp_path.resolve()
    assert cfg.ext_modules[0].name == "demo_ext"


def test_finalize_ext_modules_uses_project_name(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "my-wheel"\n\n[tool.bloodpython]\n'
    )
    cfg = load_config(tmp_path / "pyproject.toml", implicit_ext=True)
    finalize_ext_modules(cfg)
    assert cfg.ext_modules[0].name == "my_wheel._native"


def test_find_blood_package_dir_skips_build_artifacts(tmp_path: Path) -> None:
    nested = tmp_path / "blood"
    nested.mkdir()
    (nested / "package.blood").write_text('name: "nested"\n')
    skip = tmp_path / ".bloodpython" / "cache"
    skip.mkdir(parents=True)
    (skip / "package.blood").write_text('name: "ignored"\n')
    assert find_blood_package_dir(tmp_path) == nested.resolve()


def test_resolve_package_discovers_nested_manifest(tmp_path: Path) -> None:
    nested = tmp_path / "blood"
    nested.mkdir()
    (nested / "package.blood").write_text('name: "my_pkg"\n')
    ext = ExtModule(root=tmp_path)
    assert ext.resolve_package(tmp_path) == nested.resolve()


def test_resolve_package_uses_root_manifest(tmp_path: Path) -> None:
    (tmp_path / "package.blood").write_text('name: "root_pkg"\n')
    ext = ExtModule(root=tmp_path)
    assert ext.resolve_package(tmp_path) == tmp_path.resolve()


def test_find_blood_package_dir_prefers_shallowest(tmp_path: Path) -> None:
    shallow = tmp_path / "pkg"
    shallow.mkdir()
    (shallow / "package.blood").write_text('name: "shallow"\n')
    deep = tmp_path / "extra" / "nested"
    deep.mkdir(parents=True)
    (deep / "package.blood").write_text('name: "deep"\n')
    assert find_blood_package_dir(tmp_path) == shallow.resolve()
