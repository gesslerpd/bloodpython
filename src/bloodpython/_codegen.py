"""CPython C-extension shim generator for Blood `--emit-header` exports."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from bloodpython._config import (
    ABI3_LIMITED_API_HEX,
    ABI3T_LIMITED_API_HEX,
    sanitize_symbol,
)
from bloodpython._header import CFunction, CParam, SliceParam

_SIGNED_BOUNDS: dict[str, tuple[str, str]] = {
    "int8_t": ("INT8_MIN", "INT8_MAX"),
    "int16_t": ("INT16_MIN", "INT16_MAX"),
    "int32_t": ("INT32_MIN", "INT32_MAX"),
    "int64_t": ("INT64_MIN", "INT64_MAX"),
}

_UNSIGNED_MAX: dict[str, str] = {
    "uint8_t": "UINT8_MAX",
    "uint16_t": "UINT16_MAX",
    "uint32_t": "UINT32_MAX",
    "uint64_t": "UINT64_MAX",
    "size_t": "SIZE_MAX",
}

FLOAT_TYPES = frozenset({"float", "double"})
INT_TYPES = frozenset(_SIGNED_BOUNDS) | frozenset(_UNSIGNED_MAX)
_SLICE_ELEM_TYPES = INT_TYPES | FLOAT_TYPES | {"bool", "char"}


class UnsupportedTypeError(ValueError):
    """Raised when an exported C signature uses a type without a Python binding."""


@dataclass(frozen=True, slots=True)
class BoundFunction:
    """Mapping between a C `@export` function and its generated Python binding."""

    py_name: str
    c_function: CFunction
    grouped_params: list[CParam | SliceParam]


def python_name_for_export(c_name: str) -> str:
    """Compute the Python-facing function name for an exported C symbol."""
    return sanitize_symbol(c_name)


def filter_and_bind_functions(functions: list[CFunction]) -> list[BoundFunction]:
    """Bind exported C functions to Python names."""
    bound: list[BoundFunction] = []
    seen_py_names: dict[str, str] = {}

    for fn in functions:
        py_name = python_name_for_export(fn.name)
        if py_name in seen_py_names:
            raise ValueError(
                f"Python name collision for {py_name!r}: {seen_py_names[py_name]!r} and {fn.name!r}"
            )
        seen_py_names[py_name] = fn.name
        grouped = fn.grouped_params()
        validate_signature(fn.name, fn.return_type, grouped)
        bound.append(
            BoundFunction(py_name=py_name, c_function=fn, grouped_params=grouped)
        )

    return bound


def validate_signature(
    c_name: str,
    return_type: str,
    grouped_params: list[CParam | SliceParam],
) -> None:
    """Ensure every parameter and return type has a supported CPython conversion."""
    if not _is_supported_return_type(return_type):
        raise UnsupportedTypeError(
            f"Unsupported return type {return_type!r} in exported function {c_name!r}"
        )
    for param in grouped_params:
        if isinstance(param, SliceParam):
            if param.elem_c_type not in _SLICE_ELEM_TYPES:
                raise UnsupportedTypeError(
                    f"Unsupported slice element type {param.elem_c_type!r} "
                    f"for parameter {param.py_name!r} in {c_name!r}"
                )
        elif not _is_supported_param_type(param.c_type):
            raise UnsupportedTypeError(
                f"Unsupported parameter type {param.c_type!r} "
                f"for parameter {param.name!r} in {c_name!r}"
            )


def _is_supported_param_type(c_type: str) -> bool:
    return (
        c_type == "bool"
        or c_type in INT_TYPES
        or c_type in FLOAT_TYPES
        or c_type == "const char *"
    )


def _is_supported_return_type(c_type: str) -> bool:
    return c_type == "void" or _is_supported_param_type(c_type)


def _emit_param_conversion(
    lines: list[str], param: CParam | SliceParam, index: int
) -> None:
    obj = f"_bp_obj_{index}"
    if isinstance(param, SliceParam):
        buf = f"_bp_buf_{index}"
        flags = "PyBUF_SIMPLE" if param.is_const else "PyBUF_WRITABLE"
        qualifier = "const " if param.is_const else ""
        lines.append(
            f"    if (PyObject_GetBuffer({obj}, &{buf}, {flags}) != 0) goto cleanup;"
        )
        lines.append(f"    _bp_has_buf_{index} = 1;")
        if param.elem_c_type not in {
            "uint8_t",
            "int8_t",
            "char",
            "unsigned char",
            "signed char",
        }:
            lines.append(
                f"    if ((size_t){buf}.len % sizeof({param.elem_c_type}) != 0) {{"
            )
            lines.append(
                f'        PyErr_SetString(PyExc_ValueError, "buffer byte length for '
                f"'{param.py_name}' must be a multiple of sizeof({param.elem_c_type})\");"
            )
            lines.append("        goto cleanup;")
            lines.append("    }")
        lines.append(
            f"    {qualifier}{param.elem_c_type} *_bp_arg_{index}_ptr = "
            f"({qualifier}{param.elem_c_type} *){buf}.buf;"
        )
        lines.append(
            f"    size_t _bp_arg_{index}_len = (size_t){buf}.len / sizeof({param.elem_c_type});"
        )
        return

    c_type = param.c_type
    arg = f"_bp_arg_{index}"
    if c_type == "bool":
        lines.append(f"    int _bp_tmp_{index} = PyObject_IsTrue({obj});")
        lines.append(f"    if (_bp_tmp_{index} < 0) goto cleanup;")
        lines.append(f"    bool {arg} = _bp_tmp_{index} != 0;")
    elif c_type in _SIGNED_BOUNDS:
        lo, hi = _SIGNED_BOUNDS[c_type]
        lines.append(f"    long long _bp_tmp_{index} = PyLong_AsLongLong({obj});")
        lines.append(
            f"    if (_bp_tmp_{index} == -1 && PyErr_Occurred()) goto cleanup;"
        )
        lines.append(
            f"    if (_bp_tmp_{index} < ({lo}) || _bp_tmp_{index} > ({hi})) {{"
        )
        lines.append(
            f'        PyErr_Format(PyExc_OverflowError, "value out of range for {c_type}");'
        )
        lines.append("        goto cleanup;")
        lines.append("    }")
        lines.append(f"    {c_type} {arg} = ({c_type})_bp_tmp_{index};")
    elif c_type in _UNSIGNED_MAX:
        hi = _UNSIGNED_MAX[c_type]
        lines.append(
            f"    unsigned long long _bp_tmp_{index} = PyLong_AsUnsignedLongLong({obj});"
        )
        lines.append(
            f"    if (_bp_tmp_{index} == (unsigned long long)-1 && PyErr_Occurred()) goto cleanup;"
        )
        lines.append(f"    if (_bp_tmp_{index} > ({hi})) {{")
        lines.append(
            f'        PyErr_Format(PyExc_OverflowError, "value out of range for {c_type}");'
        )
        lines.append("        goto cleanup;")
        lines.append("    }")
        lines.append(f"    {c_type} {arg} = ({c_type})_bp_tmp_{index};")
    elif c_type in FLOAT_TYPES:
        lines.append(f"    double _bp_tmp_{index} = PyFloat_AsDouble({obj});")
        lines.append(
            f"    if (_bp_tmp_{index} == -1.0 && PyErr_Occurred()) goto cleanup;"
        )
        lines.append(f"    {c_type} {arg} = ({c_type})_bp_tmp_{index};")
    elif c_type == "const char *":
        lines.append(f"    const char *{arg} = NULL;")
        lines.append(f"    if (PyUnicode_Check({obj})) {{")
        lines.append(f"        Py_ssize_t _bp_str_len_{index} = 0;")
        lines.append(
            f"        {arg} = PyUnicode_AsUTF8AndSize({obj}, &_bp_str_len_{index});"
        )
        lines.append(f"        if ({arg} == NULL) goto cleanup;")
        lines.append(f"    }} else if (PyBytes_Check({obj})) {{")
        lines.append(f"        {arg} = PyBytes_AsString({obj});")
        lines.append(f"        if ({arg} == NULL) goto cleanup;")
        lines.append("    } else {")
        lines.append(
            f"        PyErr_SetString(PyExc_TypeError, \"expected str or bytes for '{param.name}'\");"
        )
        lines.append("        goto cleanup;")
        lines.append("    }")


def _emit_return_conversion(lines: list[str], return_type: str) -> None:
    if return_type == "void":
        lines.append("    Py_INCREF(Py_None);")
        lines.append("    _bp_result = Py_None;")
    elif return_type == "bool":
        lines.append("    _bp_result = PyBool_FromLong(_bp_ret ? 1 : 0);")
    elif return_type in _SIGNED_BOUNDS:
        lines.append("    _bp_result = PyLong_FromLongLong((long long)_bp_ret);")
    elif return_type in _UNSIGNED_MAX:
        lines.append(
            "    _bp_result = PyLong_FromUnsignedLongLong((unsigned long long)_bp_ret);"
        )
    elif return_type in FLOAT_TYPES:
        lines.append("    _bp_result = PyFloat_FromDouble((double)_bp_ret);")
    elif return_type == "const char *":
        lines.append("    if (_bp_ret == NULL) {")
        lines.append("        Py_INCREF(Py_None);")
        lines.append("        _bp_result = Py_None;")
        lines.append("    } else {")
        lines.append("        _bp_result = PyUnicode_FromString(_bp_ret);")
        lines.append("    }")


def _emit_wrapper_function(
    lines: list[str],
    bound: BoundFunction,
    *,
    rt_prefix: str | None,
) -> str:
    wrapper_name = f"_bp_wrap_{sanitize_symbol(bound.py_name)}"
    params = bound.grouped_params
    arity = len(params)

    if arity == 0:
        lines.append(
            f"static PyObject *{wrapper_name}(PyObject *Py_UNUSED(self),"
            " PyObject *Py_UNUSED(ignored)) {"
        )
    else:
        lines.append(
            f"static PyObject *{wrapper_name}(PyObject *Py_UNUSED(self), PyObject *args) {{"
        )

    lines.append("    PyObject *_bp_result = NULL;")
    for idx, param in enumerate(params):
        if isinstance(param, SliceParam):
            lines.append(f"    Py_buffer _bp_buf_{idx} = {{0}};")
            lines.append(f"    int _bp_has_buf_{idx} = 0;")

    if arity > 0:
        for idx in range(arity):
            lines.append(f"    PyObject *_bp_obj_{idx} = NULL;")
        fmt = "O" * arity
        targets = ", ".join(f"&_bp_obj_{idx}" for idx in range(arity))
        lines.append(
            f'    if (!PyArg_ParseTuple(args, "{fmt}:{bound.py_name}", {targets})) goto cleanup;'
        )

    if rt_prefix is not None:
        lines.append("    if (!_bp_ensure_thread()) goto cleanup;")

    for idx, param in enumerate(params):
        _emit_param_conversion(lines, param, idx)

    call_args: list[str] = []
    for idx, param in enumerate(params):
        if isinstance(param, SliceParam):
            call_args.append(f"_bp_arg_{idx}_ptr")
            call_args.append(f"_bp_arg_{idx}_len")
        else:
            call_args.append(f"_bp_arg_{idx}")

    call_expr = f"{bound.c_function.name}({', '.join(call_args)})"
    if bound.c_function.return_type == "void":
        lines.append(f"    {call_expr};")
    else:
        lines.append(f"    {bound.c_function.return_type} _bp_ret = {call_expr};")

    if rt_prefix is not None:
        lines.append(f"    int32_t _bp_trap = {rt_prefix}_last_trap_code();")
        lines.append("    if (_bp_trap != 0) {")
        lines.append(f"        const char *_bp_msg = {rt_prefix}_last_trap_msg();")
        lines.append(
            '        PyErr_Format(PyExc_RuntimeError, "%s (blood trap code %d)", '
            '_bp_msg != NULL ? _bp_msg : "blood runtime trap", (int)_bp_trap);'
        )
        lines.append("        goto cleanup;")
        lines.append("    }")

    _emit_return_conversion(lines, bound.c_function.return_type)

    lines.append("cleanup:")
    for idx in range(arity - 1, -1, -1):
        if isinstance(params[idx], SliceParam):
            lines.append(
                f"    if (_bp_has_buf_{idx}) PyBuffer_Release(&_bp_buf_{idx});"
            )
    lines.append("    return _bp_result;")
    lines.append("}")
    lines.append("")
    return wrapper_name


def generate_c_wrapper(
    *,
    module_name: str,
    header_include: str | Path,
    bound_functions: list[BoundFunction],
    rt_prefix: str | None,
    abi_mode: str = "abi3",
    abi_version_hex: str | None = None,
    gil_free: bool = True,
    doc: str | None = None,
) -> str:
    """Generate a complete CPython C-extension wrapper source file.

    Supports three CPython ABI modes:
    - ``"abi3t"``: PEP 803 free-threading-agnostic Stable ABI (Python 3.15+,
      PEP 793 ``PyModExport_<name>`` slots).
    - ``"abi3"``: PEP 384 Stable ABI (GIL-enabled CPython, multi-phase
      ``PyModuleDef_Init``).
    - ``"unstable"``: Full version-specific CPython API (fallback when a
      stable ABI is unavailable, e.g. pre-3.15 free-threaded Python).
    """
    leaf_name = module_name.rsplit(".", maxsplit=1)[-1]
    include_name = Path(header_include).as_posix()
    mod_doc = doc or f"Python bindings for Blood extension module '{module_name}'."
    escaped_doc = mod_doc.replace("\\", "\\\\").replace('"', '\\"')
    gil_slot_value = "Py_MOD_GIL_NOT_USED" if gil_free else "Py_MOD_GIL_USED"

    if abi_mode == "abi3t":
        effective_hex = abi_version_hex or ABI3T_LIMITED_API_HEX
    elif abi_mode == "abi3":
        effective_hex = abi_version_hex or ABI3_LIMITED_API_HEX
    elif abi_mode == "unstable":
        effective_hex = None
    else:
        raise ValueError(f"Unsupported abi_mode: {abi_mode!r}")

    lines: list[str] = [
        "/* Generated by bloodpython. Do not edit. */",
        "#define PY_SSIZE_T_CLEAN",
    ]
    if abi_mode == "abi3t":
        lines.append(f"#define Py_TARGET_ABI3T {effective_hex}")
    elif abi_mode == "abi3":
        lines.append(f"#define Py_LIMITED_API {effective_hex}")

    lines.extend(
        [
            "#include <Python.h>",
            "#include <limits.h>",
            "#include <stdbool.h>",
            "#include <stddef.h>",
            "#include <stdint.h>",
            f'#include "{include_name}"',
            "",
        ]
    )

    if rt_prefix is not None:
        lines.extend(
            [
                "static _Thread_local int _bp_thread_registered = 0;",
                "",
                "static int _bp_ensure_thread(void) {",
                "    if (!_bp_thread_registered) {",
                f"        if ({rt_prefix}_thread_enter() != 0) {{",
                (
                    "            PyErr_SetString(PyExc_RuntimeError,"
                    ' "failed to register thread with Blood runtime");'
                ),
                "            return 0;",
                "        }",
                "        _bp_thread_registered = 1;",
                "    }",
                "    return 1;",
                "}",
                "",
            ]
        )

    method_entries: list[str] = []
    for bound in bound_functions:
        wrapper_name = _emit_wrapper_function(lines, bound, rt_prefix=rt_prefix)
        flags = "METH_NOARGS" if not bound.grouped_params else "METH_VARARGS"
        c_doc = f"Blood export `{bound.c_function.name}`."
        method_entries.append(
            f'    {{"{bound.py_name}", (PyCFunction){wrapper_name}, {flags}, "{c_doc}"}},'
        )

    lines.append("static PyMethodDef _bp_methods[] = {")
    lines.extend(method_entries)
    lines.append("    {NULL, NULL, 0, NULL}")
    lines.append("};")
    lines.append("")

    lines.extend(
        [
            "static int _bp_exec_module(PyObject *Py_UNUSED(module)) {",
        ]
    )
    if rt_prefix is not None:
        lines.append("    if (!_bp_ensure_thread()) return -1;")
    lines.extend(
        [
            "    return 0;",
            "}",
            "",
        ]
    )

    if abi_mode == "abi3t":
        lines.extend(
            [
                "PyABIInfo_VAR(_bp_abi_info);",
                "",
                "static PySlot _bp_module_slots[] = {",
                "    PySlot_DATA(Py_mod_abi, &_bp_abi_info),",
                f'    PySlot_DATA(Py_mod_name, "{module_name}"),',
                f'    PySlot_DATA(Py_mod_doc, "{escaped_doc}"),',
                "    PySlot_STATIC_DATA(Py_mod_methods, _bp_methods),",
                f"    PySlot_UINT64(Py_mod_gil, {gil_slot_value}),",
                "    PySlot_FUNC(Py_mod_exec, _bp_exec_module),",
                "    PySlot_END",
                "};",
                "",
                f"PyMODEXPORT_FUNC PyModExport_{leaf_name}(void) {{",
                "    return _bp_module_slots;",
                "}",
                "",
            ]
        )
    else:
        lines.extend(
            [
                "static PyModuleDef_Slot _bp_module_slots[] = {",
                "    {Py_mod_exec, _bp_exec_module},",
                "#ifdef Py_mod_gil",
                f"    {{Py_mod_gil, {gil_slot_value}}},",
                "#endif",
                "    {0, NULL}",
                "};",
                "",
                "static struct PyModuleDef _bp_module = {",
                "    PyModuleDef_HEAD_INIT,",
                f'    "{module_name}",',
                f'    "{escaped_doc}",',
                "    0,",
                "    _bp_methods,",
                "    _bp_module_slots,",
                "    NULL,",
                "    NULL,",
                "    NULL",
                "};",
                "",
                f"PyMODINIT_FUNC PyInit_{leaf_name}(void) {{",
                "    return PyModuleDef_Init(&_bp_module);",
                "}",
                "",
            ]
        )
    return "\n".join(lines)


_PARAM_C_PY: dict[str, str] = {
    "bool": "bool",
    "const char *": "str | bytes",
}
_RETURN_C_PY: dict[str, str] = {
    "bool": "bool",
    "void": "None",
    "const char *": "str | None",
}


def _py_scalar_type(c_type: str, *, for_return: bool) -> str:
    if c_type in INT_TYPES:
        return "int"
    if c_type in FLOAT_TYPES:
        return "float"
    table = _RETURN_C_PY if for_return else _PARAM_C_PY
    return table.get(c_type, "object")


def _py_param_type(param: CParam | SliceParam) -> str:
    if isinstance(param, SliceParam):
        return "Buffer"
    return _py_scalar_type(param.c_type, for_return=False)


def _py_return_type(c_type: str) -> str:
    return _py_scalar_type(c_type, for_return=True)


def _stub_param_list(grouped_params: list[CParam | SliceParam]) -> list[str]:
    params = [
        f"{p.py_name if isinstance(p, SliceParam) else p.name}: {_py_param_type(p)}"
        for p in grouped_params
    ]
    if params:
        params.append("/")
    return params


def _stub_signature(bound: BoundFunction) -> str:
    params = ", ".join(_stub_param_list(bound.grouped_params))
    ret = _py_return_type(bound.c_function.return_type)
    return f"def {bound.py_name}({params}) -> {ret}: ..."


def generate_stub(bound_functions: list[BoundFunction], *, module_name: str) -> str:
    """Render a PEP 484 ``.pyi`` stub for a bound Blood extension module."""
    uses_buffer = any(
        isinstance(param, SliceParam)
        for bound in bound_functions
        for param in bound.grouped_params
    )

    lines = [
        f'"""Type stubs for Blood extension module `{module_name}` (generated by bloodpython)."""',
        "",
    ]
    if uses_buffer:
        lines.extend(["from collections.abc import Buffer", ""])
    lines.extend(_stub_signature(bound) for bound in bound_functions)
    if not bound_functions:
        lines.append("# No exported functions found.")
    lines.append("")
    return "\n".join(lines)
