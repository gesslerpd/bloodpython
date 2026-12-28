# bloodpython

A toolkit for building Python extension modules written in [Blood](https://github.com/anomalyco/blood).

**bloodpython** is a [Hatchling](https://hatch.pypa.io/) / [Setuptools](https://setuptools.pypa.io/) plugin: Blood → static lib + CPython shim → wheel with a `.pyi` stub. Add [`bloodpython` on PyPI](https://pypi.org/project/bloodpython/) to `build-system.requires` only (not runtime).

## Quick start (Hatchling)

Default extension: `my_pkg._native` (from project name `my-pkg`). Blood manifests and `@export` are documented in the official [package guide](https://github.com/anomalyco/blood/blob/master/docs/guide/packages.md).

`pyproject.toml`

```toml
[project]
name = "my-pkg"
version = "0.1.0"
requires-python = ">=3.10"

[build-system]
requires = ["hatchling>=1.25", "bloodpython>=0.1"]
build-backend = "hatchling.build"

[tool.hatch.build.hooks.bloodpython]
```

`blood/package.blood`

```blood
Package { name: "my_ext", ffi: Ffi { symbols: ["*"] } }
```

`blood/lib.blood`

```blood
@export("add")
pub fn add(a: i64, b: i64) -> i64 { a + b }
```

`src/my_pkg/__init__.py`

```python
from my_pkg import _native


def add(a: int, b: int) -> int:
    return _native.add(a, b)
```

Build and install (install [Blood](https://github.com/anomalyco/blood#get-started) first; needs Clang 16+ per [Blood’s platforms](https://github.com/anomalyco/blood#get-started), plus CPython headers):

```sh
uv build --wheel && uv pip install dist/*.whl
# or: python -m build --wheel && pip install dist/*.whl
```

After install:

```python
>>> from my_pkg import add
>>> add(19, 23)
42
```

Optional — append to `pyproject.toml` (`name` and `root` only; other keys are rejected):

```toml
[[tool.bloodpython.ext_module]]
name = "my_pkg._native"
root = "blood"
```

Setuptools: use `requires = ["setuptools>=75", "bloodpython>=0.1"]`, `build-backend = "setuptools.build_meta"`, and `MANIFEST.in` with `include *.blood` if you ship sdists. Blood compiler override: `BLOOD_EXE` (see [Blood install](https://github.com/anomalyco/blood#get-started)). Shim linker override: `BLOOD_CC`. Cache: `.bloodpython/` (gitignore).

## Prerequisites

| When | Need |
|---|---|
| **Build** | Python **≥ 3.11** (hooks), CPython headers for your target version, [Blood toolchain](https://github.com/anomalyco/blood#get-started) (Clang **16+** on Linux; [targets](https://github.com/anomalyco/blood/blob/master/docs/targets.md) if you cross-compile) |
| **Install wheel** | **3.10+** (`abi3`) or **3.15+** (`abi3t`, incl. free-threaded `3.15t`) |

**Blood docs:** [blood-lang.org](https://blood-lang.org) · [Guide](https://github.com/anomalyco/blood/blob/master/docs/guide/README.md) · [Packages & `package.blood`](https://github.com/anomalyco/blood/blob/master/docs/guide/packages.md) · [Compiler workflow / cache](https://github.com/anomalyco/blood/blob/master/docs/compiler-workflow.md)

## Wheel ABI tags

Tags come from the **Python used to build** ([PEP 425](https://peps.python.org/pep-0425/)); not configurable in TOML.

| Build interpreter | ABI | Typical tag | Installs on |
|---|---|---|---|
| 3.15+ (regular or `3.15t`) | [abi3t](https://peps.python.org/pep-0803/) | `cp315-abi3.abi3t-*` | 3.15+ regular and free-threaded |
| 3.10–3.14 regular | [abi3](https://peps.python.org/pep-0384/) | `cp310-abi3-*` | 3.10+ |
| 3.13t–3.14t | unstable | `cpXY-cpXYt-*` | matching `t` only |

Stable ABI failures may fall back to the full C API. Build on **3.15** for one broad 3.15+ wheel; on **3.10–3.14** for pre-3.15 users.

## FFI types

| Blood / C | Python in | Python out |
|---|---|---|
| integers, `size_t` | `int` | `int` |
| `f32`, `f64` | `float` / `int` | `float` |
| `bool` | truthy | `bool` |
| `CStr` / `char *` | `str` / `bytes` | `str \| None` |
| `[T]` / `mut [T]` slices | `Buffer` | — |
| `void` | — | `None` |

Runtime traps → `RuntimeError`. Multiple extensions per process are supported (bloodpython passes a unique Blood `--rt-prefix` per extension). For FFI and exports beyond this table, see the [Blood guide](https://github.com/anomalyco/blood/blob/master/docs/guide/README.md).

## Troubleshooting

- **`Python.h` missing** — install dev headers; build with the interpreter you target.
- **Blood / Clang** — follow [Get started](https://github.com/anomalyco/blood#get-started); `blood --version`; Clang 16+ or `BLOOD_CC`.
- **Wrong tag** — rebuild with another Python; delete `.bloodpython/` and `dist/`.
- **Import errors** — `from my_pkg import _native`, not the `.so` filename.
