from __future__ import annotations

import zipfile

import pytest

from asteroid_pip._resolve import (
    ResolvedWheel,
    _classify_source,
    parse_wheel_filename,
    top_level_modules,
)


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("msgpack-1.2.2-cp313-cp313-linux_armv7l.whl", ("msgpack", "1.2.2", "linux_armv7l")),
        ("requests-2.34.2-py3-none-any.whl", ("requests", "2.34.2", "any")),
        (
            "cryptography-50.0.1-cp313-abi3-linux_armv7l.whl",
            ("cryptography", "50.0.1", "linux_armv7l"),
        ),
        # 6-field form: distribution-version-build-python-abi-platform
        ("foo-1.0-1-py3-none-any.whl", ("foo", "1.0", "any")),
    ],
)
def test_parse_wheel_filename(filename: str, expected: tuple[str, str, str]) -> None:
    assert parse_wheel_filename(filename) == expected


def test_parse_wheel_filename_rejects_garbage() -> None:
    with pytest.raises(ValueError):
        parse_wheel_filename("not-a-wheel.whl")


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.piwheels.org/simple/msgpack/msgpack-1.2.2.whl", "piwheels"),
        ("https://pypi.org/simple/requests/", "pypi"),
        ("https://files.pythonhosted.org/packages/.../requests-2.34.2.whl", "pypi"),
        ("https://example.internal/mirror/requests.whl", "unknown"),
    ],
)
def test_classify_source(url: str, expected: str) -> None:
    assert _classify_source(url) == expected


def test_top_level_modules_from_metadata(tmp_path) -> None:
    whl = tmp_path / "pkg-1.0-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w") as zf:
        zf.writestr("pkg/__init__.py", "")
        zf.writestr("pkg-1.0.dist-info/top_level.txt", "pkg\n_pkg_ext\n")
    assert top_level_modules(whl) == ["pkg", "_pkg_ext"]


def test_top_level_modules_falls_back_to_distribution_name(tmp_path) -> None:
    # PEP 427: a wheel filename normalizes runs of "-_." in the distribution
    # name to "_", so a real wheel never has a literal "-" here.
    whl = tmp_path / "my_thing-1.0-py3-none-any.whl"
    with zipfile.ZipFile(whl, "w") as zf:
        zf.writestr("my_thing/__init__.py", "")
    assert top_level_modules(whl) == ["my_thing"]


def test_resolved_wheel_pure_property(tmp_path) -> None:
    w = ResolvedWheel(
        name="requests",
        version="2.34.2",
        path=tmp_path / "x.whl",
        source="pypi",
        platform_tag="any",
    )
    assert w.pure
    w2 = ResolvedWheel(
        name="msgpack",
        version="1.2.2",
        path=tmp_path / "y.whl",
        source="piwheels",
        platform_tag="linux_armv7l",
    )
    assert not w2.pure
