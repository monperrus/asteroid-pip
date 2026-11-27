"""Thin wrapper around ``adb`` for the operations asteroid-pip needs:
pushing wheels, running pip as the ``ceres`` user, and checking free space.

`adb shell` on this watch runs as root, not ``ceres`` — the user everything
else (BLE shell, watch-agent, SSH) runs as (plan-pypi.md, Phase 0 findings).
Every command that should land in ``ceres``'s home goes through
``sudo -u ceres -H``.

The watch's adbd (android-tools 5.1.1) predates the ``shell_v2`` protocol, so
``adb shell`` exits 0 whatever the remote command did and ends lines with
``\r\n``. ``_shell`` therefore sends the remote status back as a marker line.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

DEFAULT_USER = "ceres"
_STATUS = re.compile(r"@@asteroid-pip-rc=(\d+)\s*$")


class AdbError(RuntimeError):
    pass


def _adb_base(serial: str | None) -> list[str]:
    return ["adb", "-s", serial] if serial else ["adb"]


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise AdbError(f"{' '.join(cmd)} failed:\n{proc.stderr or proc.stdout}")
    return proc.stdout


def _shell(command: str, serial: str | None = None) -> str:
    """Run ``command`` with ``adb shell``; raise ``AdbError`` when it exits
    non-zero on the watch, or when its status never arrives."""
    cmd = _adb_base(serial) + ["shell", f"(\n{command}\n); echo \"@@asteroid-pip-rc=$?\""]
    out = _run(cmd).replace("\r", "")
    match = _STATUS.search(out)
    if match is None:
        raise AdbError(f"adb shell {command!r}: no exit status from the watch:\n{out}")
    if match[1] != "0":
        raise AdbError(f"adb shell {command!r} exited {match[1]}:\n{out[: match.start()]}")
    return out[: match.start()]


def shell(command: str, *, as_user: str | None = DEFAULT_USER, serial: str | None = None) -> str:
    """Run ``command`` on the watch. Wrapped in ``sudo -u <as_user> -H sh -c``
    unless ``as_user`` is ``None``."""
    if as_user:
        wrapped = f"sudo -u {as_user} -H sh -c {shlex.quote(command)}"
    else:
        wrapped = command
    return _shell(wrapped, serial)


def whoami(serial: str | None = None) -> str:
    return _shell("whoami", serial).strip()


def push(local: Path, remote: str, serial: str | None = None) -> None:
    _run(_adb_base(serial) + ["push", str(local), remote])


def pull(remote: str, local: Path, serial: str | None = None) -> None:
    _run(_adb_base(serial) + ["pull", remote, str(local)])


def free_space_mb(path: str = "/", *, serial: str | None = None) -> int:
    """Free space on ``path``'s filesystem, in MB, via ``df -m``."""
    out = _shell(f"df -m {shlex.quote(path)}", serial)
    lines = [line for line in out.splitlines() if line.strip()]
    if len(lines) < 2:
        raise AdbError(f"could not parse df output:\n{out}")
    fields = lines[1].split()
    # Filesystem 1M-blocks Used Available Use% Mounted-on
    return int(fields[3])


def list_sonames(serial: str | None = None) -> str:
    """Raw ``ls /lib /usr/lib`` text, the format ``_gate.load_sonames``
    parses and ``watch-sonames.txt`` stores."""
    return _shell("ls /lib /usr/lib", serial)


def push_wheels_and_install(
    wheel_paths: list[Path],
    package_names: list[str],
    *,
    remote_dir: str = "/home/ceres/wheels",
    user: str = DEFAULT_USER,
    serial: str | None = None,
) -> str:
    """Push wheels to a temp dir under ``adb shell``'s (root) tmp, move+chown
    them into ``remote_dir`` under ``user``, install with ``pip --no-index``,
    then remove the pushed wheels. Returns pip's combined output."""
    tmp_remote = "/tmp/asteroid-pip-wheels"
    _shell(f"rm -rf {tmp_remote} && mkdir -p {tmp_remote}", serial)
    for whl in wheel_paths:
        push(whl, f"{tmp_remote}/{whl.name}", serial=serial)
    _shell(
        f"mkdir -p {remote_dir} && mv {tmp_remote}/*.whl {remote_dir}/ && "
        f"chown {user}:{user} {remote_dir}/*.whl && rmdir {tmp_remote}",
        serial,
    )
    install_cmd = (
        f"python3 -m pip install --user --no-index --find-links {remote_dir} "
        f"--only-binary=:all: " + " ".join(shlex.quote(n) for n in package_names)
    )
    out = shell(install_cmd, as_user=user, serial=serial)
    shell(f"rm -rf {remote_dir}", as_user=None, serial=serial)
    return out


def import_check(
    module_names: list[str], *, user: str = DEFAULT_USER, serial: str | None = None
) -> dict[str, bool]:
    """Try importing each module on the watch as ``user``; return a
    ``{module: ok}`` map. One process per module, so one failure doesn't
    hide the rest."""
    results: dict[str, bool] = {}
    for mod in module_names:
        try:
            shell(f"python3 -c 'import {shlex.quote(mod)}'", as_user=user, serial=serial)
            results[mod] = True
        except AdbError:
            results[mod] = False
    return results
