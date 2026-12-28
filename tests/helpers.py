from pathlib import Path

from bloodpython._config import TargetPythonInfo

REPO_ROOT = Path(__file__).resolve().parents[1]
BLOOD_PKG = REPO_ROOT / "examples" / "blood_hatchling" / "blood"


def target_python(
    version: tuple[int, int],
    *,
    gil_disabled: bool = False,
) -> TargetPythonInfo:
    return TargetPythonInfo(
        executable=Path("/usr/bin/python3"),
        version_info=version,
        include_dir=Path("/usr/include/python"),
        ext_suffix=f".cpython-{version[0]}{version[1]}{'t' if gil_disabled else ''}.so",
        extension_suffixes=(),
        gil_disabled=gil_disabled,
    )
