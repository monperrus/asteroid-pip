from __future__ import annotations

import subprocess
from unittest.mock import patch

import pytest

from asteroid_pip import _device


def _watch(stdout: str = "", remote_rc: int = 0) -> str:
    """What the watch's adbd 5.1.1 sends: CRLF lines, then the status marker."""
    return (stdout + f"@@asteroid-pip-rc={remote_rc}\n").replace("\n", "\r\n")


def _fake_run(returncode: int = 0, stdout: str = "", stderr: str = "", remote_rc: int = 0):
    """adb itself exits ``returncode``; ``adb shell`` on this watch exits 0
    whatever the remote command did, which only the marker reports."""

    def run(cmd, capture_output=True, text=True):  # noqa: ANN001
        out = _watch(stdout, remote_rc) if returncode == 0 else stdout
        return subprocess.CompletedProcess(cmd, returncode, stdout=out, stderr=stderr)

    return run


def test_shell_wraps_with_sudo_by_default() -> None:
    captured = {}

    def fake_run(cmd, **kwargs):  # noqa: ANN001
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=_watch("ok\n"), stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        out = _device.shell("python3 -m pip --version")
    assert out == "ok\n"
    joined = " ".join(captured["cmd"])
    assert "sudo -u ceres -H sh -c" in joined
    assert "shell" in captured["cmd"]


def test_shell_no_user_wrap_when_as_user_none() -> None:
    captured = {}

    def fake_run(cmd, **kwargs):  # noqa: ANN001
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=_watch(), stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        _device.shell("whoami", as_user=None)
    assert captured["cmd"][-1].startswith("(\nwhoami\n);")
    assert "sudo" not in captured["cmd"][-1]


def test_shell_raises_adberror_when_adb_fails() -> None:
    with patch("subprocess.run", side_effect=_fake_run(returncode=1, stderr="boom")):
        with pytest.raises(_device.AdbError, match="boom"):
            _device.shell("whatever")


def test_shell_raises_adberror_on_remote_failure_despite_adb_exit_0() -> None:
    fake = _fake_run(stdout="sh: nope: not found\n", remote_rc=127)
    with patch("subprocess.run", side_effect=fake):
        with pytest.raises(_device.AdbError, match="exited 127:\nsh: nope: not found"):
            _device.shell("nope")


def test_shell_raises_adberror_without_status_marker() -> None:
    def run(cmd, **kwargs):  # noqa: ANN001
        return subprocess.CompletedProcess(cmd, 0, stdout="partial\r\n", stderr="")

    with patch("subprocess.run", side_effect=run):
        with pytest.raises(_device.AdbError, match="no exit status"):
            _device.shell("whatever")


def test_shell_output_has_no_cr_and_no_marker() -> None:
    with patch("subprocess.run", side_effect=_fake_run(stdout="a\nb")):
        assert _device.shell("x") == "a\nb"


def test_free_space_mb_parses_df_output() -> None:
    df_output = (
        "Filesystem      1M-blocks  Used Available Use% Mounted on\n"
        "/dev/mmcblk0p35      2350  1701       607  73% /\n"
    )
    with patch("subprocess.run", side_effect=_fake_run(stdout=df_output)):
        assert _device.free_space_mb() == 607


def test_free_space_mb_raises_on_unparseable_output() -> None:
    with patch("subprocess.run", side_effect=_fake_run(stdout="garbage")):
        with pytest.raises(_device.AdbError):
            _device.free_space_mb()


def test_import_check_reports_per_module_pass_fail() -> None:
    calls = []

    def fake_run(cmd, **kwargs):  # noqa: ANN001
        calls.append(cmd)
        # fail the second module (bad_module), succeed the rest
        rc = 1 if "bad_module" in " ".join(cmd) else 0
        return subprocess.CompletedProcess(cmd, 0, stdout=_watch("", rc), stderr="")

    with patch("subprocess.run", side_effect=fake_run):
        results = _device.import_check(["good_module", "bad_module"])
    assert results == {"good_module": True, "bad_module": False}


def test_adb_base_includes_serial_when_given() -> None:
    assert _device._adb_base(None) == ["adb"]
    assert _device._adb_base("ABC123") == ["adb", "-s", "ABC123"]
