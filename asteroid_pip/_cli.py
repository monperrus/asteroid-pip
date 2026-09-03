"""Command-line entry point.

    asteroid-pip resolve <requirement>...     # download wheels only
    asteroid-pip check <wheel-or-dir>          # run the ABI gate, no device needed
    asteroid-pip snapshot-sonames              # refresh watch-sonames.txt from the device
    asteroid-pip install <requirement>...      # resolve, gate, push, install, smoke-test

See the package README for the full walkthrough and plan-pypi.md for the
design this implements.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from . import _device, _gate, _report, _resolve

DEFAULT_SONAMES_PATH = Path(__file__).resolve().parent.parent / "watch-sonames.txt"
DEFAULT_GLIBC_CEILING = (2, 41)
DEFAULT_MIN_FREE_MB = 50


def _parse_glibc(text: str) -> tuple[int, int]:
    major, minor = text.split(".")
    return int(major), int(minor)


def _load_sonames(path: Path) -> set[str]:
    if not path.exists():
        raise SystemExit(
            f"error: {path} not found. Run 'asteroid-pip snapshot-sonames' against "
            f"the watch first, or pass --sonames."
        )
    return _gate.load_sonames(path.read_text())


def _gate_wheels(
    wheel_paths: list[Path], sonames: set[str], glibc_ceiling: tuple[int, int]
) -> dict[Path, list[_gate.SoGateResult]]:
    return {w: _gate.gate_wheel(w, sonames, glibc_ceiling) for w in wheel_paths}


def _print_gate_report(gated: dict[Path, list[_gate.SoGateResult]], as_json: bool) -> bool:
    """Print the gate results; return True iff everything passed."""
    all_ok = True
    if as_json:
        payload = []
        for wheel, results in gated.items():
            wheel_ok = all(r.ok for r in results)
            all_ok = all_ok and wheel_ok
            payload.append(
                {
                    "wheel": wheel.name,
                    "pure_python": not results,
                    "ok": wheel_ok,
                    "extensions": [
                        {
                            "member": r.member,
                            "ok": r.ok,
                            "needed": r.needed,
                            "missing": r.missing,
                            "max_glibc": r.max_glibc,
                            "reasons": r.reasons,
                        }
                        for r in results
                    ],
                }
            )
        print(_report.as_json(payload))
        return all_ok

    rows = []
    for wheel, results in gated.items():
        if not results:
            rows.append([wheel.name, "-", "OK", "pure Python"])
            continue
        for r in results:
            status = "OK" if r.ok else "REFUSE"
            all_ok = all_ok and r.ok
            rows.append([wheel.name, r.member.rsplit("/", 1)[-1], status, "; ".join(r.reasons)])
    print(_report.table(["wheel", "extension", "status", "reason"], rows))
    return all_ok


def cmd_resolve(args: argparse.Namespace) -> int:
    dest = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="asteroid-pip-"))
    resolved = _resolve.resolve(args.requirement, dest, use_piwheels=not args.no_piwheels)
    if args.json:
        print(
            _report.as_json(
                [
                    {"name": w.name, "version": w.version, "source": w.source, "path": str(w.path)}
                    for w in resolved
                ]
            )
        )
    else:
        rows = [[w.name, w.version, w.source, w.path.name] for w in resolved]
        print(_report.table(["name", "version", "source", "wheel"], rows))
        print(f"\n{len(resolved)} wheel(s) in {dest}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    sonames = _load_sonames(Path(args.sonames))
    ceiling = _parse_glibc(args.glibc_ceiling)
    target = Path(args.target)
    wheel_paths = sorted(target.glob("*.whl")) if target.is_dir() else [target]
    if not wheel_paths:
        raise SystemExit(f"error: no .whl files found at {target}")
    gated = _gate_wheels(wheel_paths, sonames, ceiling)
    ok = _print_gate_report(gated, args.json)
    return 0 if ok else 1


def cmd_snapshot_sonames(args: argparse.Namespace) -> int:
    listing = _device.list_sonames(serial=args.serial)
    out = Path(args.output)
    out.write_text(listing)
    print(f"wrote {out} ({len(_gate.load_sonames(listing))} names)")
    return 0


def cmd_install(args: argparse.Namespace) -> int:
    sonames = _load_sonames(Path(args.sonames))
    ceiling = _parse_glibc(args.glibc_ceiling)

    with tempfile.TemporaryDirectory(prefix="asteroid-pip-") as tmp:
        dest = Path(tmp)
        resolved = _resolve.resolve(args.requirement, dest, use_piwheels=not args.no_piwheels)
        if not resolved:
            print("nothing resolved", file=sys.stderr)
            return 1

        gated = _gate_wheels([w.path for w in resolved], sonames, ceiling)
        ok = _print_gate_report(gated, args.json)
        if not ok:
            print(
                "\nrefused: one or more wheels need something the watch doesn't have; "
                "not pushing anything.",
                file=sys.stderr,
            )
            return 1

        total_mb = sum(w.path.stat().st_size for w in resolved) // (1024 * 1024) + 1
        free_mb = _device.free_space_mb(serial=args.serial)
        if free_mb - total_mb < args.min_free_mb:
            print(
                f"refused: installing would use ~{total_mb}MB, leaving "
                f"{free_mb - total_mb}MB free (below the {args.min_free_mb}MB floor).",
                file=sys.stderr,
            )
            return 1

        if args.dry_run:
            print(
                f"\ndry run: would push {len(resolved)} wheel(s) (~{total_mb}MB), "
                f"{free_mb}MB free on device."
            )
            return 0

        pip_output = _device.push_wheels_and_install(
            [w.path for w in resolved],
            [w.name for w in resolved],
            user=args.user,
            serial=args.serial,
        )
        print(pip_output)

        modules = sorted({m for w in resolved for m in _resolve.top_level_modules(w.path)})
        results = _device.import_check(modules, user=args.user, serial=args.serial)
        if args.json:
            print(_report.as_json(results))
        else:
            rows = [[m, "ok" if ok else "FAILED"] for m, ok in sorted(results.items())]
            print(_report.table(["module", "import"], rows))
        return 0 if all(results.values()) else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="asteroid-pip", description="Install pip packages on an AsteroidOS watch over adb."
    )
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--serial", default=None, help="adb device serial (adb -s)")
    p.add_argument("--sonames", default=str(DEFAULT_SONAMES_PATH), help="path to watch-sonames.txt")
    p.add_argument(
        "--glibc-ceiling", default="2.41", help="highest allowed GLIBC_x.y symbol (default: 2.41)"
    )
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("resolve", help="download wheels only, no device needed")
    r.add_argument("requirement", nargs="+")
    r.add_argument("--out", default=None, help="destination directory (default: a temp dir)")
    r.add_argument("--no-piwheels", action="store_true", help="PyPI only")
    r.set_defaults(func=cmd_resolve)

    c = sub.add_parser("check", help="run the ABI gate against a wheel or a directory of wheels")
    c.add_argument("target", help="a .whl file or a directory containing .whl files")
    c.set_defaults(func=cmd_check)

    s = sub.add_parser("snapshot-sonames", help="refresh watch-sonames.txt from the device")
    s.add_argument("--output", default=str(DEFAULT_SONAMES_PATH))
    s.set_defaults(func=cmd_snapshot_sonames)

    i = sub.add_parser("install", help="resolve, gate, push, install, and smoke-test")
    i.add_argument("requirement", nargs="+")
    i.add_argument("--no-piwheels", action="store_true", help="PyPI only")
    i.add_argument(
        "--dry-run", action="store_true", help="resolve and gate, but don't touch the device"
    )
    i.add_argument(
        "--user", default=_device.DEFAULT_USER, help="watch user to install as (default: ceres)"
    )
    i.add_argument("--min-free-mb", type=int, default=DEFAULT_MIN_FREE_MB)
    i.set_defaults(func=cmd_install)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
