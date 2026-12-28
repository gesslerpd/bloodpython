from pathlib import Path

from helpers import target_python

from bloodpython._config import ABI3_WHEEL_FLOOR, ABI3T_INTRODUCED
from bloodpython._packaging import BuildResult, wheel_tag


def _result(abi_mode: str) -> BuildResult:
    return BuildResult(
        module_name="demo._native",
        ext_path=Path("demo/_native.so"),
        stub_path=None,
        abi_mode=abi_mode,
    )


def test_compute_wheel_tag_abi3t() -> None:
    tag = wheel_tag(
        target_python((3, 15)),
        {_result("abi3t").abi_mode},
        platform_tag="linux_x86_64",
    )
    abi3t_tag = f"cp{ABI3T_INTRODUCED[0]}{ABI3T_INTRODUCED[1]}"
    assert tag == f"{abi3t_tag}-abi3.abi3t-linux_x86_64"


def test_compute_wheel_tag_abi3() -> None:
    tag = wheel_tag(
        target_python((3, 12)),
        {_result("abi3").abi_mode},
        platform_tag="linux_x86_64",
    )
    abi3_tag = f"cp{ABI3_WHEEL_FLOOR[0]}{ABI3_WHEEL_FLOOR[1]}"
    assert tag == f"{abi3_tag}-abi3-linux_x86_64"


def test_compute_wheel_tag_unstable_freethreaded() -> None:
    tag = wheel_tag(
        target_python((3, 14), gil_disabled=True),
        {_result("unstable").abi_mode},
        platform_tag="linux_x86_64",
    )
    assert tag == "cp314-cp314t-linux_x86_64"
