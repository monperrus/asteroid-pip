"""ABI gate: decide whether a wheel's compiled extensions will run on the
watch, before anything is pushed over adb.

Two independent checks, both driven by ``readelf``, against every ``.so``
found inside a wheel:

- every ``DT_NEEDED`` soname must already exist on the watch (catches the
  numpy/openblas class of failure: a piwheels wheel linking a Debian library
  the opkg feed does not carry);
- the highest ``GLIBC_x.y`` symbol version referenced must not exceed the
  watch's installed glibc (catches future piwheels glibc drift, and is the
  same check used for opkg ipks in plan-pypi.md's "glibc / feed version
  drift" section).

The parsing functions take ``readelf`` text output directly so they are
testable without a toolchain or a device attached; :func:`inspect_so` and
:func:`gate_wheel` do the actual subprocess/zipfile work.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

_NEEDED_RE = re.compile(r"Shared library:\s*\[([^\]]+)\]")
_GLIBC_RE = re.compile(r"GLIBC_(\d+)\.(\d+)")


def parse_needed(readelf_d_output: str) -> list[str]:
    """Extract DT_NEEDED sonames from ``readelf -d`` output."""
    return _NEEDED_RE.findall(readelf_d_output)


def parse_glibc_versions(readelf_v_output: str) -> list[tuple[int, int]]:
    """Extract every ``GLIBC_x.y`` symbol-version reference from ``readelf -V``
    output, as ``(major, minor)`` tuples."""
    return [(int(a), int(b)) for a, b in _GLIBC_RE.findall(readelf_v_output)]


def max_glibc_version(versions: list[tuple[int, int]]) -> tuple[int, int] | None:
    return max(versions) if versions else None


def load_sonames(listing: str) -> set[str]:
    """Parse the output of ``ls /lib /usr/lib`` (as captured by
    ``watch-sonames.txt``) into the set of filenames present on the watch.

    ``ls`` of multiple directories prints one blank-line-separated block per
    directory, each starting with ``<dir>:``; this keeps only filenames.
    """
    names: set[str] = set()
    for line in listing.splitlines():
        line = line.strip()
        if not line or line.endswith(":"):
            continue
        names.add(line)
    return names


def _soname_satisfied(needed: str, present: set[str]) -> bool:
    if needed in present:
        return True
    # accept a present unversioned/differently-versioned name for the same
    # library, e.g. wheel wants libssl.so.3, watch lists libssl.so -> ok to
    # treat as present only when an exact versioned match isn't required;
    # be conservative and only strip a trailing .so.N down to .so as a
    # fallback, not the reverse.
    base = needed.split(".so")[0] + ".so"
    return base in present


@dataclass
class SoGateResult:
    member: str
    needed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    max_glibc: tuple[int, int] | None = None
    glibc_ceiling: tuple[int, int] = (2, 41)

    @property
    def ok(self) -> bool:
        return not self.missing and (self.max_glibc is None or self.max_glibc <= self.glibc_ceiling)

    @property
    def reasons(self) -> list[str]:
        reasons = []
        if self.missing:
            reasons.append("missing soname(s): " + ", ".join(self.missing))
        if self.max_glibc is not None and self.max_glibc > self.glibc_ceiling:
            got = f"{self.max_glibc[0]}.{self.max_glibc[1]}"
            ceil = f"{self.glibc_ceiling[0]}.{self.glibc_ceiling[1]}"
            reasons.append(f"needs GLIBC_{got}, watch has {ceil}")
        return reasons


def gate_so(
    member: str,
    needed: list[str],
    glibc_versions: list[tuple[int, int]],
    present_sonames: set[str],
    glibc_ceiling: tuple[int, int] = (2, 41),
) -> SoGateResult:
    missing = [n for n in needed if not _soname_satisfied(n, present_sonames)]
    return SoGateResult(
        member=member,
        needed=needed,
        missing=missing,
        max_glibc=max_glibc_version(glibc_versions),
        glibc_ceiling=glibc_ceiling,
    )


def inspect_so(path: Path) -> tuple[list[str], list[tuple[int, int]]]:
    """Run ``readelf -d``/``readelf -V`` on a real file and parse the output."""
    d = subprocess.run(
        ["readelf", "-d", str(path)], capture_output=True, text=True, check=False
    ).stdout
    v = subprocess.run(
        ["readelf", "-V", str(path)], capture_output=True, text=True, check=False
    ).stdout
    return parse_needed(d), parse_glibc_versions(v)


def gate_wheel(
    wheel_path: Path,
    present_sonames: set[str],
    glibc_ceiling: tuple[int, int] = (2, 41),
) -> list[SoGateResult]:
    """Gate every ``.so`` inside a wheel. Returns one :class:`SoGateResult`
    per compiled extension found; an empty list means a pure-Python wheel."""
    results: list[SoGateResult] = []
    with zipfile.ZipFile(wheel_path) as zf:
        so_members = [n for n in zf.namelist() if n.endswith(".so")]
        if not so_members:
            return results
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for member in so_members:
                extracted = Path(zf.extract(member, path=tmp_path))
                needed, glibc_versions = inspect_so(extracted)
                results.append(
                    gate_so(member, needed, glibc_versions, present_sonames, glibc_ceiling)
                )
    return results
