"""Parser for C headers emitted by `blood build --emit-header`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

_COMMENT_RE = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_EXTERN_FN_RE = re.compile(
    r"\bextern\s+([^;{()]*?[\s*])([A-Za-z_][A-Za-z0-9_]*)\s*\(([^;{}]*)\)\s*;",
    re.MULTILINE,
)
_RUNTIME_SUFFIXES = (
    "_thread_enter",
    "_thread_leave",
    "_last_trap_code",
    "_last_trap_msg",
    "_cdylib_last_trap",
)
_SIZE_TYPES = {"size_t"}
_PTR_PARAM_RE = re.compile(r"^(const\s+)?([A-Za-z_][A-Za-z0-9_\s]*?)\s*\*+\s*$")


def _normalize_c_type(raw: str) -> str:
    collapsed = " ".join(raw.split())
    collapsed = re.sub(r"\s*\*\s*", " *", collapsed)
    collapsed = re.sub(r"\*\s+", "* ", collapsed)
    return collapsed.strip()


def _split_param(raw: str) -> CParam:
    text = " ".join(raw.split())
    # Split trailing identifier (parameter name) from type.
    match = re.match(r"^(.*?)([A-Za-z_][A-Za-z0-9_]*)$", text)
    if not match:
        raise ValueError(f"Could not parse C parameter declaration: {raw!r}")
    c_type = _normalize_c_type(match.group(1))
    name = match.group(2)
    return CParam(name=name, c_type=c_type)


@dataclass(frozen=True, slots=True)
class CParam:
    """A single parameter in a C function declaration."""

    name: str
    c_type: str


@dataclass(frozen=True, slots=True)
class SliceParam:
    """A collapsed Blood `(T *x_ptr, size_t x_len)` slice ABI parameter."""

    py_name: str
    ptr_name: str
    len_name: str
    elem_c_type: str
    is_const: bool


@dataclass(frozen=True, slots=True)
class CFunction:
    """A C function declaration parsed from a Blood-emitted header."""

    name: str
    return_type: str
    params: list[CParam] = field(default_factory=list)

    def grouped_params(self) -> list[CParam | SliceParam]:
        """Group Blood `(ptr, len)` slice pairs into high-level `SliceParam`s."""
        grouped: list[CParam | SliceParam] = []
        idx = 0
        while idx < len(self.params):
            current = self.params[idx]
            if idx + 1 < len(self.params):
                nxt = self.params[idx + 1]
                ptr_match = _PTR_PARAM_RE.match(current.c_type)
                if (
                    ptr_match
                    and nxt.c_type in _SIZE_TYPES
                    and current.name.endswith("_ptr")
                    and nxt.name.endswith("_len")
                    and current.name[:-4] == nxt.name[:-4]
                ):
                    is_const = ptr_match.group(1) is not None
                    elem_c_type = " ".join(ptr_match.group(2).split())
                    grouped.append(
                        SliceParam(
                            py_name=current.name[:-4],
                            ptr_name=current.name,
                            len_name=nxt.name,
                            elem_c_type=elem_c_type,
                            is_const=is_const,
                        )
                    )
                    idx += 2
                    continue
            grouped.append(current)
            idx += 1
        return grouped


@dataclass(frozen=True, slots=True)
class ParsedHeader:
    """Structured representation of a `blood build --emit-header` file."""

    functions: list[CFunction]
    runtime_symbols: list[str]
    rt_prefix: str | None


def _is_runtime_symbol(name: str) -> bool:
    return any(name.endswith(suffix) for suffix in _RUNTIME_SUFFIXES)


_RT_PREFIX_SUFFIXES = ("_last_trap_code", "_thread_enter")


def _detect_rt_prefix(runtime_symbols: list[str]) -> str | None:
    for suffix in _RT_PREFIX_SUFFIXES:
        for sym in runtime_symbols:
            if sym.endswith(suffix):
                return sym[: -len(suffix)]
    return None


def _parse_params(params_raw: str) -> list[CParam]:
    if not params_raw or params_raw == "void":
        return []
    return [
        _split_param(part.strip()) for part in params_raw.split(",") if part.strip()
    ]


def parse_header_text(source: str) -> ParsedHeader:
    """Parse C function declarations from header text emitted by Blood."""
    stripped = _COMMENT_RE.sub("", source)
    # Remove extern "C" { ... } wrapper tokens while keeping declarations inside.
    stripped = re.sub(r'extern\s+"C"\s*\{', "", stripped)

    functions: list[CFunction] = []
    runtime_symbols: list[str] = []

    for match in _EXTERN_FN_RE.finditer(stripped):
        name = match.group(2)
        if _is_runtime_symbol(name):
            runtime_symbols.append(name)
            continue
        functions.append(
            CFunction(
                name=name,
                return_type=_normalize_c_type(match.group(1)),
                params=_parse_params(match.group(3).strip()),
            )
        )

    return ParsedHeader(
        functions=functions,
        runtime_symbols=runtime_symbols,
        rt_prefix=_detect_rt_prefix(runtime_symbols),
    )


def parse_header(header_path: Path) -> ParsedHeader:
    """Parse a C header file emitted by `blood build --emit-header`."""
    return parse_header_text(header_path.read_text(encoding="utf-8"))
