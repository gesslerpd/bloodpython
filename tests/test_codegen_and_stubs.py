import pytest

from bloodpython._codegen import (
    UnsupportedTypeError,
    filter_and_bind_functions,
    generate_c_wrapper,
    generate_stub,
)
from bloodpython._header import CFunction, parse_header_text

HEADER = """
extern int64_t ml_add(int64_t a, int64_t b);
extern uint64_t ml_sum_u8(const uint8_t *data_ptr, size_t data_len);
extern void ml_scale_f64(double *xs_ptr, size_t xs_len, double factor);
extern void ml_reset(void);
extern int32_t ml_rt_thread_enter(void);
extern int32_t ml_rt_last_trap_code(void);
extern const char *ml_rt_last_trap_msg(void);
"""


def test_generate_c_wrapper_and_stub() -> None:
    parsed = parse_header_text(HEADER)
    bound = filter_and_bind_functions(parsed.functions)
    assert [fn.py_name for fn in bound] == [
        "ml_add",
        "ml_sum_u8",
        "ml_scale_f64",
        "ml_reset",
    ]

    c_src = generate_c_wrapper(
        module_name="pkg.demo",
        header_include="demo.h",
        bound_functions=bound,
        rt_prefix=parsed.rt_prefix,
        abi_mode="abi3",
        abi_version_hex="0x030c0000",
    )
    assert "#define Py_LIMITED_API 0x030c0000" in c_src
    assert "PyMODINIT_FUNC PyInit_demo(void)" in c_src
    assert "ml_rt_last_trap_code()" in c_src
    assert "PyBUF_SIMPLE" in c_src and "PyBUF_WRITABLE" in c_src

    c_src_3t = generate_c_wrapper(
        module_name="pkg.demo",
        header_include="demo.h",
        bound_functions=bound,
        rt_prefix=parsed.rt_prefix,
        abi_mode="abi3t",
        abi_version_hex="0x030f0000",
    )
    assert "#define Py_TARGET_ABI3T 0x030f0000" in c_src_3t
    assert "PyMODEXPORT_FUNC PyModExport_demo(void)" in c_src_3t

    str_src = generate_c_wrapper(
        module_name="pkg.greet",
        header_include="greet.h",
        bound_functions=filter_and_bind_functions(
            parse_header_text("extern int64_t greet(const char *name);").functions
        ),
        rt_prefix=None,
        abi_mode="abi3t",
    )
    assert "PyUnicode_AsUTF8AndSize" in str_src

    stub = generate_stub(bound, module_name="pkg.demo")
    assert "def ml_add(a: int, b: int, /) -> int: ..." in stub
    assert "def ml_sum_u8(data: Buffer, /) -> int: ..." in stub


def test_python_name_collision() -> None:
    fn = CFunction(name="dup", return_type="void", params=[])
    with pytest.raises(ValueError, match="collision"):
        filter_and_bind_functions([fn, fn])


def test_unsupported_type_rejected() -> None:
    with pytest.raises(UnsupportedTypeError, match="Unsupported return type"):
        filter_and_bind_functions(
            parse_header_text("extern struct Pair make_pair(int64_t a);").functions
        )
