"""Minimal Hatchling + bloodpython example."""

from blood_hatchling import _native

add = _native.add
sum_bytes = _native.sum_u8


def main() -> None:
    print(
        f"blood_hatchling: add(19, 23) = {add(19, 23)}, sum_bytes(b'blood') = {sum_bytes(b'blood')}"
    )
