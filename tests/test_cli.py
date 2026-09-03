from __future__ import annotations

from asteroid_pip._cli import build_parser


def test_resolve_subcommand_parses() -> None:
    args = build_parser().parse_args(["resolve", "requests", "bleak"])
    assert args.command == "resolve"
    assert args.requirement == ["requests", "bleak"]
    assert args.no_piwheels is False


def test_install_subcommand_defaults() -> None:
    args = build_parser().parse_args(["install", "msgpack"])
    assert args.command == "install"
    assert args.user == "ceres"
    assert args.min_free_mb == 50
    assert args.dry_run is False


def test_global_flags_before_subcommand() -> None:
    args = build_parser().parse_args(["--json", "--serial", "ABC123", "check", "some.whl"])
    assert args.json is True
    assert args.serial == "ABC123"
    assert args.target == "some.whl"


def test_check_requires_target() -> None:
    import pytest

    with pytest.raises(SystemExit):
        build_parser().parse_args(["check"])


def test_default_glibc_ceiling() -> None:
    args = build_parser().parse_args(["resolve", "x"])
    assert args.glibc_ceiling == "2.41"
