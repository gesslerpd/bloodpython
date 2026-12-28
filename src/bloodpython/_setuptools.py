"""Setuptools entry point (lazy-loads setuptools integration)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from setuptools import Distribution


def finalize_distribution_options(dist: Distribution) -> None:
    """Setuptools entry point; defers importing setuptools command classes."""
    from bloodpython._setuptools_plugin import apply

    apply(dist)
