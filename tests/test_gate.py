from __future__ import annotations

from asteroid_pip._gate import (
    SoGateResult,
    gate_so,
    gate_wheel,
    load_sonames,
    max_glibc_version,
    parse_glibc_versions,
    parse_needed,
)

READELF_D_MSGPACK = """
Dynamic section at offset 0x1f000 contains 24 entries:
  Tag        Type                         Name/Value
 0x00000001 (NEEDED)                     Shared library: [libc.so.6]
 0x0000000e (SONAME)                     Library soname: [_cmsgpack.cpython-313.so]
"""

READELF_D_CFFI = """
 0x00000001 (NEEDED)                     Shared library: [libffi.so.8]
 0x00000001 (NEEDED)                     Shared library: [libc.so.6]
 0x00000001 (NEEDED)                     Shared library: [ld-linux-armhf.so.3]
"""

READELF_V_SAMPLE = """
Version needed section '.gnu.version_r' contains 2 entries:
  Addr: 0x0000000000000000  Offset: 0x000010b0  Link: 6 (.dynstr)
  0x0000: Version: 1  File: libc.so.6  Cnt: 3
  0x0010:   Name: GLIBC_2.4  Flags: none  Version: 4
  0x0020:   Name: GLIBC_2.38  Flags: none  Version: 3
  0x0030:   Name: GLIBC_2.34  Flags: none  Version: 2
"""


def test_parse_needed() -> None:
    assert parse_needed(READELF_D_MSGPACK) == ["libc.so.6"]
    assert parse_needed(READELF_D_CFFI) == ["libffi.so.8", "libc.so.6", "ld-linux-armhf.so.3"]


def test_parse_glibc_versions() -> None:
    versions = parse_glibc_versions(READELF_V_SAMPLE)
    assert set(versions) == {(2, 4), (2, 38), (2, 34)}
    assert max_glibc_version(versions) == (2, 38)


def test_parse_glibc_versions_empty() -> None:
    assert parse_glibc_versions("no version info here") == []
    assert max_glibc_version([]) is None


def test_load_sonames() -> None:
    listing = """/lib:
libc.so.6
libc.so

/usr/lib:
libffi.so.8
libssl.so.3
"""
    names = load_sonames(listing)
    assert names == {"libc.so.6", "libc.so", "libffi.so.8", "libssl.so.3"}


def test_gate_so_ok_when_all_present_and_glibc_within_ceiling() -> None:
    result = gate_so(
        "msgpack/_cmsgpack.so",
        needed=["libc.so.6"],
        glibc_versions=[(2, 4)],
        present_sonames={"libc.so.6"},
        glibc_ceiling=(2, 41),
    )
    assert result.ok
    assert result.missing == []
    assert result.reasons == []


def test_gate_so_refuses_missing_soname() -> None:
    result = gate_so(
        "numpy/_core/_multiarray_umath.so",
        needed=["libopenblas.so.0", "libc.so.6"],
        glibc_versions=[(2, 38)],
        present_sonames={"libc.so.6"},
        glibc_ceiling=(2, 41),
    )
    assert not result.ok
    assert result.missing == ["libopenblas.so.0"]
    assert any("missing soname" in r for r in result.reasons)


def test_gate_so_refuses_glibc_above_ceiling() -> None:
    result = gate_so(
        "future/_ext.so",
        needed=["libc.so.6"],
        glibc_versions=[(2, 45)],
        present_sonames={"libc.so.6"},
        glibc_ceiling=(2, 41),
    )
    assert not result.ok
    assert result.missing == []
    assert any("GLIBC_2.45" in r for r in result.reasons)


def test_gate_so_accepts_versioned_soname_fallback() -> None:
    # wheel needs libssl.so.3; watch listing has the same base name present
    result = gate_so(
        "cryptography/_rust.so",
        needed=["libssl.so.3"],
        glibc_versions=[],
        present_sonames={"libssl.so"},
        glibc_ceiling=(2, 41),
    )
    assert result.ok


def test_gate_wheel_pure_python_has_no_extensions(tmp_path) -> None:
    import zipfile

    whl = tmp_path / "purepkg-1.0-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w") as zf:
        zf.writestr("purepkg/__init__.py", "x = 1\n")
        zf.writestr("purepkg-1.0.dist-info/METADATA", "Metadata-Version: 2.1\n")
    assert gate_wheel(whl, present_sonames=set()) == []


def test_sogateresult_dataclass_defaults() -> None:
    r = SoGateResult(member="x.so")
    assert r.ok  # no needed, no missing, no glibc info -> ok
