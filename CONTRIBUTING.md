# Developing bloodpython

Notes for hacking on this repository. End-user documentation is in [README.md](README.md).

## Setup

```sh
git clone https://github.com/gesslerpd/bloodpython.git
cd bloodpython
uv sync
```

That installs **bloodpython** in editable form and dev tools (`pytest`, `ruff`, `hatchling`, `setuptools`).

You still need the [Blood toolchain](https://github.com/anomalyco/blood#get-started) (Clang **16+** on Linux per Blood’s platform table) on `PATH`, or set `BLOOD_EXE` / `BLOOD_CC`, for integration tests and example builds. See the [Blood guide](https://github.com/anomalyco/blood/blob/master/docs/guide/README.md) and [compiler workflow](https://github.com/anomalyco/blood/blob/master/docs/compiler-workflow.md) for installs, caches, and targets.

## Checks

```sh
uv run ruff format --check
uv run ruff check
uv run pytest
```

CI runs the same on Python 3.11–3.15 (see [.github/workflows/ci.yml](.github/workflows/ci.yml)).

## How the build pipeline works

1. `blood build --emit staticlib --emit-header --rt-prefix <unique>` in the Blood package directory.
2. Parse the emitted C header (Blood slice pairs `(ptr, size_t len)` collapse to one Python `Buffer` argument).
3. Generate a CPython shim (`abi3` / `abi3t` / `unstable`) and compile it with Clang against the target interpreter’s headers.
4. Link the static library + shim into `.abi3.so`, `.abi3t.so`, or the platform `EXT_SUFFIX`.
5. Write a `.pyi` next to the extension in the wheel (or `src/` tree during development).

Implementation layout:

| Module | Role |
|---|---|
| `_config.py` | TOML loading, `ExtModule`, ABI resolution, target Python probe |
| `_toolchain.py` | `blood` / Clang discovery, subprocess helpers |
| `_header.py` / `_codegen.py` | Header parse, C shim and stub generation |
| `_build.py` | `BloodProject` orchestration |
| `_packaging.py` | Wheel tags, `BuildResult`, Hatch `force_include` paths |
| `_hatch.py` | Hatchling build hook |
| `_setuptools_plugin.py` | Setuptools `build_ext` / `bdist_wheel` hooks |
| `_setuptools.py` | Lazy loader for the setuptools entry point |

ABI constants: `ABI3_WHEEL_FLOOR` (3.10 wheel tag / minimum limited API), `ABI3T_INTRODUCED` (3.15, PEP 803). Compile-time `Py_LIMITED_API` uses `max(build Python, floor)`.

## Building the examples

Example projects are **not** uv workspace members. They mirror what downstream users do, with one extra step when you are changing **bloodpython** locally:

```sh
# repo root — once per venv
uv pip install -e . hatchling setuptools

cd examples/blood_hatchling
uv build --wheel --no-build-isolation
uv pip install dist/*.whl
python -m blood_hatchling
```

Use `--no-build-isolation` so the wheel build sees your editable **bloodpython**. Downstream users with **bloodpython** only in `build-system.requires` can omit it and use normal isolated builds.

Repeat under `examples/blood_setuptools` with `python -m blood_setuptools`.

Do not create a virtualenv **inside** an example directory; Hatchling sdists reject absolute symlinks from nested `.venv` trees.

`tests/test_example_wheels.py` automates copy → wheel → fresh venv → `python -m …` for both examples (skipped when Blood/Clang are missing).

## Integration tests

Most tests are unit tests and need no Blood toolchain.

Tests in `tests/test_integration.py` compile real extensions and need:

- `blood` and Clang 16+ (same as production builds)
- Optional uv-managed interpreters:
  - `~/.local/share/uv/python/cpython-3.12-linux-x86_64-gnu` — abi3 on 3.12
  - `~/.local/share/uv/python/cpython-3.15-linux-x86_64-gnu` — abi3t build
  - `~/.local/share/uv/python/cpython-3.15+freethreaded-linux-x86_64-gnu` — abi3t on `3.15t`

Install extras with e.g. `uv python install 3.12 3.15`.

## Design constraints (current)

- **Minimal TOML** — `ext_module` tables only allow `name` and `root`; toolchain is env-only.
- **No editable-install special casing** in the setuptools example; src layouts rely on Setuptools discovery.
- **Single build facade** — `BloodProject.build_one` / `build_all`; plugins do not call internal `_build_extension` directly.

## Release / packaging

This package uses `uv_build` as its own build backend ([pyproject.toml](pyproject.toml)). Hatch and Setuptools integration is via `project.entry-points` only; consumers add **bloodpython** to their `build-system.requires`.

## User-facing docs

When changing behavior, update [README.md](README.md) (usage, ABI table, troubleshooting) and keep this file for contributor-only workflow. Match the examples under [examples/blood_hatchling/](examples/blood_hatchling/) and [examples/blood_setuptools/](examples/blood_setuptools/).