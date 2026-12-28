"""Minimal Setuptools + bloodpython example."""

from blood_setuptools import _native

add = _native.add
sum_bytes = _native.sum_u8


def main() -> None:
    print(
        f"blood_setuptools: add(19, 23) = {add(19, 23)}",
        f"sum_bytes(b'blood') = {sum_bytes(b'blood')}",
    )
