"""Resolve requirements to wheels on the host, using PyPI plus piwheels as
`extra-index-url` for the ARM platform wheels PyPI does not publish.

Provenance note (see plan-pypi.md, "Index policy: PyPI + piwheels"): pip's
resolver does not guarantee `index-url` is preferred over `extra-index-url`
per package. Verified directly for a pure-Python package (`requests`): with
both indexes active, pip served piwheels' rebuild instead of PyPI's, and the
two files have different sha256 hashes despite matching name/version (content
was identical when diffed; the hash differs only because of the zip
container). :func:`resolve` therefore records the actual index that served
each wheel, parsed from pip's own `-v` output, rather than assuming it.
"""

from __future__ import annotations

import re
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

PIWHEELS_INDEX = "https://www.piwheels.org/simple"

# The watch: AsteroidOS sawfish, armv7vehf-neon, Python 3.13.4 (opkg's
# python3-core; a matching cp313 ABI). See plan-pypi.md.
WATCH_PYTHON_VERSION = "3.13"
WATCH_IMPLEMENTATION = "cp"
WATCH_ABI_TAGS = ["cp313", "abi3", "none"]
WATCH_PLATFORM_TAGS = [
    "linux_armv7l",
    "manylinux2014_armv7l",
    "manylinux_2_17_armv7l",
    "any",
]

_PROVENANCE_RE = re.compile(r"Obtaining dependency information for (\S+) from (https?://\S+)")


@dataclass
class ResolvedWheel:
    name: str
    version: str
    path: Path
    source: str  # "pypi", "piwheels", or "unknown"
    platform_tag: str

    @property
    def pure(self) -> bool:
        return self.platform_tag == "any"


def parse_wheel_filename(filename: str) -> tuple[str, str, str]:
    """Return ``(name, version, platform_tag)`` from a wheel filename, per
    the wheel filename spec (PEP 427): 5 or 6 ``-``-separated fields."""
    stem = filename[:-4] if filename.endswith(".whl") else filename
    parts = stem.split("-")
    if len(parts) == 5:
        name, version, _python_tag, _abi_tag, platform_tag = parts
    elif len(parts) == 6:
        name, version, _build_tag, _python_tag, _abi_tag, platform_tag = parts
    else:
        raise ValueError(f"not a valid wheel filename: {filename!r}")
    return name, version, platform_tag


def top_level_modules(wheel_path: Path) -> list[str]:
    """Importable top-level module/package names for a wheel, for the
    post-install smoke test. Prefers the wheel's own ``top_level.txt``;
    falls back to the normalized distribution name."""
    with zipfile.ZipFile(wheel_path) as zf:
        for name in zf.namelist():
            if name.endswith(".dist-info/top_level.txt"):
                text = zf.read(name).decode("utf-8", "replace")
                mods = [line.strip() for line in text.splitlines() if line.strip()]
                if mods:
                    return mods
    dist_name, _version, _platform = parse_wheel_filename(wheel_path.name)
    return [dist_name.replace("-", "_")]


def _classify_source(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if "piwheels" in host:
        return "piwheels"
    if "pypi.org" in host or "pythonhosted" in host:
        return "pypi"
    return "unknown"


def resolve(
    requirements: list[str],
    dest: Path,
    use_piwheels: bool = True,
    python_version: str = WATCH_PYTHON_VERSION,
    abi_tags: list[str] | None = None,
    platform_tags: list[str] | None = None,
) -> list[ResolvedWheel]:
    """Download wheels for ``requirements`` (and their dependency closure)
    into ``dest``, only-binary, tagged for the watch. Never falls back to an
    sdist: the watch has no compiler.
    """
    dest.mkdir(parents=True, exist_ok=True)
    abi_tags = abi_tags if abi_tags is not None else WATCH_ABI_TAGS
    platform_tags = platform_tags if platform_tags is not None else WATCH_PLATFORM_TAGS

    cmd = [
        "python3",
        "-m",
        "pip",
        "download",
        "-v",
        "--only-binary=:all:",
        "--python-version",
        python_version,
        "--implementation",
        WATCH_IMPLEMENTATION,
        "-d",
        str(dest),
    ]
    for abi in abi_tags:
        cmd += ["--abi", abi]
    for plat in platform_tags:
        cmd += ["--platform", plat]
    if use_piwheels:
        cmd += ["--extra-index-url", PIWHEELS_INDEX]
    cmd += list(requirements)

    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    output = proc.stdout + proc.stderr

    provenance: dict[str, str] = {}
    for name, url in _PROVENANCE_RE.findall(output):
        provenance[name.lower()] = _classify_source(url)

    resolved = []
    for whl in sorted(dest.glob("*.whl")):
        name, version, platform_tag = parse_wheel_filename(whl.name)
        source = provenance.get(name.lower(), "unknown")
        resolved.append(
            ResolvedWheel(
                name=name, version=version, path=whl, source=source, platform_tag=platform_tag
            )
        )
    return resolved
