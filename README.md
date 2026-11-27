# asteroid-pip

Install pip packages — including ones with compiled C extensions — on an
AsteroidOS smartwatch, over USB adb, without a compiler on the watch and
without breaking the base image.

This README is a complete, standalone guide to getting `pip` working on
AsteroidOS and installing packages with it, both by hand and with this tool.
Every claim below was verified by hand first — running the commands, reading
`readelf` output, diffing wheels — before this tool automated it.

Everything here was verified on a real device: Huawei Watch 2, AsteroidOS
`sawfish`, `armv7vehf-neon`, Python 3.13.4 (from `opkg`'s `python3-core`).
Package versions and feed contents will drift; the *method* is what's
guaranteed to still be right.

## Why this isn't just `pip install`

Three things about this watch make "just run pip" not work:

1. **No pip on the image.** AsteroidOS's `python3-core` doesn't include pip,
   and there's no `python3-pip` package in the feed. You bootstrap it with
   `ensurepip`, and even that needs a few extra stdlib packages first (below).
2. **No compiler on the watch.** There's no `gcc`, no `make`. Every install
   has to be a prebuilt wheel — pip must never fall back to building an
   sdist on the device.
3. **Almost no ARM wheels on PyPI.** PyPI has essentially no
   `armv7l`/`cp313` binary wheels for CPython 3.13. Anything with a C
   extension (`cryptography`, `pyyaml`, `numpy`, `msgpack`, `psutil`, `cffi`,
   ...) has to come from [piwheels](https://www.piwheels.org/), a third-party
   ARM wheel builder — and even then, only for packages that don't need a
   system library the watch's opkg feed doesn't carry (numpy needs
   `libopenblas.so.0`; there is no openblas package for this image).

On top of that, two watch-specific gotchas that will cost you an hour each if
you don't know them going in:

- **`adb shell` is root, not `ceres`.** Every application on the watch — the
  BLE debug shell, `watch-agent`, SSH access — runs as `ceres`. If you run
  `pip install --user` bare under
  `adb shell`, it installs into `/home/root/.local`, which nothing on the
  watch will ever look at. Always go through `sudo -u ceres -H <command>`
  when driving the watch over adb (drop it if you're in an actual
  `ssh ceres@watch` session).
- **Wi-Fi is normally off, and may not even be configured.** If
  `connmanctl services` on the watch prints nothing, there's no network path
  at all except USB. `opkg update`, `opkg install`, and `pip install` against
  a remote index will all fail with `Could not resolve hostname`. The fix
  every time is: fetch the artifact (`.ipk` or `.whl`) on the host, which has
  internet, and `adb push` it — never try to get the watch itself online
  just to install one package.

## Part 1 — bootstrap pip on a fresh watch

Do this once per watch (or once per reflash). All commands assume `adb` is
connected (`adb devices` shows the watch) and, unless noted, are run via
`adb shell`.

### 1. Get a Python interpreter on the watch

AsteroidOS `sawfish`/`armv7vehf-neon` ships Python as several separate opkg
components rather than one `python3` package:

```sh
echo "" | sudo -S opkg update
echo "" | sudo -S opkg install python3-core python3-compression python3-json
```

### 2. Install `python3-ensurepip` and the stdlib splits pip needs

AsteroidOS packages the Python standard library as many small opkg
components, not one blob. `python3-ensurepip` alone is not enough — pip's
own code (mostly its vendored dependencies, like `rich` and `distlib`)
imports several stdlib modules that live in their own packages:

```sh
echo "" | sudo -S opkg install python3-ensurepip python3-sqlite3 \
  python3-image python3-tomllib python3-mmap python3-xmlrpc python3-terminal
```

| Package | Why pip needs it |
|---|---|
| `python3-ensurepip` | the bootstrap mechanism itself |
| `python3-sqlite3` | not required by pip itself, but by most real programs; install it here while you're at it |
| `python3-image` | ships `colorsys.py` — yes, really; that's just where the OE Python recipe puts it, and pip's vendored `rich` imports it |
| `python3-tomllib` | `pip._vendor.distlib` imports it |
| `python3-mmap` | `pip._vendor.cachecontrol` imports it |
| `python3-xmlrpc` | `pip._vendor.distlib.compat` imports it |
| `python3-terminal` | ships `pty.py`; pulled in defensively, not confirmed strictly required |

**This list can go stale** as pip and AsteroidOS's Python packaging both
move. If you hit a fresh `ModuleNotFoundError` during `ensurepip` on a newer
image, don't fix it one module at a time — pull pip's actual bundled wheel
from the watch and diff its imports against what's already there:

```sh
adb pull /usr/lib/python3.13/ensurepip/_bundled/pip-*.whl .
python3 - <<'EOF'
import ast, sys, zipfile
STDLIB = set(sys.stdlib_module_names) - set(sys.builtin_module_names)
imports = set()
with zipfile.ZipFile("pip-25.3-py3-none-any.whl") as z:  # match the actual filename
    for n in z.namelist():
        if n.endswith(".py"):
            try:
                tree = ast.parse(z.read(n))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(a.name.split(".")[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    imports.add(node.module.split(".")[0])
print(sorted(m for m in imports if m in STDLIB))
EOF
```

Then `adb shell 'ls /usr/lib/python3.13 /usr/lib/python3.13/lib-dynload'` and
diff by hand, or use `asteroid-pip`'s gate machinery (see Part 3) — the point
is to find every gap in one pass instead of five separate `adb shell`
round-trips.

### 3. The glibc floor problem, and why `--nodeps` is correct here

The AsteroidOS nightly feed is a **single rolling feed with no dated
snapshots** — there's no way to ask for "the feed as it was when this image
was built". If your watch's `libc6` doesn't match the feed's current
`libc6` (very likely, since the feed moves and your image doesn't), `opkg`
will refuse most `python3-*` 3.13.12 packages with a dependency error, or
try to drag `libc6` — and 500+ other packages, including the kernel — along
with them. **Do not let it.**

This is not a real ABI incompatibility. OpenEmbedded's automatic
shared-library dependency generator stamps every package that links libc
with `Depends: libc6 (>= <whatever was in the build sysroot>)`, regardless of
which glibc symbol versions the binary actually uses — and glibc is
backward compatible, so a binary built against a newer glibc almost always
runs fine on an older one, as long as it doesn't reference a symbol version
that's actually new. Check the real requirement with `readelf -V`:

```sh
readelf -V /usr/lib/python3.13/lib-dynload/_sqlite3*.so | grep -o 'GLIBC_[0-9.]*' | sort -V
```

If the highest version there is at or below your watch's glibc (check with
`opkg list-installed | grep libc6`), it's safe to install ignoring the
synthetic floor:

```sh
echo "" | sudo -S opkg install --nodeps python3-sqlite3
```

`--nodeps` skips **all** dependency checking, not just the libc6 floor — read
the package's real `Depends` line first (`opkg info <pkg>`) and make sure
every non-libc6 dependency is already satisfied.

If the watch has no Wi-Fi (see above), `opkg install` can't fetch the `.ipk`
even after this — fetch it on the host and push it:

```sh
# on the host:
curl -sfO https://release.asteroidos.org/nightlies/ipk/armv7vehf-neon/python3-sqlite3_3.13.12-r0_armv7vehf-neon.ipk
adb push python3-sqlite3_3.13.12-r0_armv7vehf-neon.ipk /tmp/
adb shell 'echo "" | sudo -S opkg install --nodeps /tmp/python3-sqlite3_3.13.12-r0_armv7vehf-neon.ipk'
```

Record what you fetched this way — the feed is rolling, so today's URL may
serve different bytes tomorrow. See [`ipk-mirror/SOURCES.txt`](ipk-mirror/SOURCES.txt).

### 4. Bootstrap pip as `ceres`

```sh
adb shell 'sudo -u ceres -H python3 -m ensurepip --user'
adb shell 'sudo -u ceres -H python3 -m pip --version'
```

If this fails with a version-mismatch complaint from `ensurepip`, run pip
directly from inside its bundled wheel instead (a wheel is a zip, and pip is
importable from it without "installing" anything first):

```sh
adb shell 'sudo -u ceres -H sh -c "
  W=\$(echo /usr/lib/python3.13/ensurepip/_bundled/pip-*.whl)
  python3 \"\$W/pip\" install --user \"\$W\"
"'
```

### 5. Configure pip

```sh
adb shell 'sudo -u ceres -H mkdir -p /home/ceres/.config/pip'
cat > /tmp/pip.conf <<'EOF'
[global]
extra-index-url = https://www.piwheels.org/simple
only-binary = :all:
no-cache-dir = true
user = true
disable-pip-version-check = true
EOF
adb push /tmp/pip.conf /tmp/pip.conf
adb shell 'cp /tmp/pip.conf /home/ceres/.config/pip/pip.conf && chown ceres:ceres /home/ceres/.config/pip/pip.conf'
```

- `extra-index-url` adds piwheels for the ARM wheels PyPI doesn't have.
  `index-url` is left at pip's default (PyPI) — **but see the note below,
  this doesn't mean "pure Python always comes from PyPI".**
- `only-binary = :all:` is load-bearing: without it, pip will try to build
  an sdist on the watch and fail, possibly after filling up the disk with a
  half-finished build.
- `no-cache-dir` matters on a device this tight on space.

**Provenance note, verified directly:** with both indexes configured, pip's
resolver does *not* reliably prefer PyPI over piwheels for a pure-Python
package. Downloading `requests` with only PyPI configured, and again with
piwheels also configured, produced two `.whl` files with **different sha256
hashes** for the same name and version — piwheels rebuilds pure-Python
wheels too. Diffing the extracted contents of both found zero differences
(same source, same metadata — only the zip container differs), so this
wasn't a supply-chain problem in this instance, but don't assume it always
will be. Pin exact versions — and hashes, where it matters — rather than
trusting "pure Python" to imply "came from PyPI".

## Part 2 — the disk

The root filesystem on this device is 2.3 GB and starts out around 90%+
full. Before installing anything: `df -h /`. If you're under ~200 MB free,
reclaim space first — the biggest, safest wins on a stock image are usually:
vacuuming and capping the systemd journal (`journalctl --vacuum-size=16M`,
then set `SystemMaxUse=`/`SystemMaxFileSize=`/`MaxRetentionSec=` in
`/etc/systemd/journald.conf` so it doesn't grow back), `opkg clean` to empty
the download cache, and trimming `/etc/opkg/base-feeds.conf` down to the
feeds you actually use (a full AsteroidOS nightly feed list covers dozens of
unrelated devices). Together these typically reclaim several hundred MB with
nothing to reinstall afterward.

`asteroid-pip install` refuses to push anything that would leave the watch
under 50 MB free (`--min-free-mb`, default 50).

## Part 3 — installing packages

### With `asteroid-pip`

```sh
pip install git+https://github.com/monperrus/asteroid-pip   # once, on the host
asteroid-pip snapshot-sonames    # once, and after any opkg change on the watch
asteroid-pip install requests msgpack cryptography
```

From a checkout, `pip install -e '.[dev]'` instead; the checkout already has a
`watch-sonames.txt` for the Huawei Watch 2, so `snapshot-sonames` is only needed
for another watch or after opkg changes.

This resolves each package (PyPI + piwheels), runs the ABI gate on every
compiled extension in every wheel (see below), refuses before touching the
device if anything won't run, checks free space, pushes, installs offline
with `pip --no-index`, and smoke-tests by importing each package's top-level
module on the watch.

```
asteroid-pip resolve <req>...        # download only, print name/version/source
asteroid-pip check <wheel-or-dir>    # run the ABI gate, no device needed
asteroid-pip snapshot-sonames        # refresh watch-sonames.txt from the device
asteroid-pip install <req>...        # the full pipeline
```

Global flags (`--json`, `--serial`, `--sonames`, `--glibc-ceiling`) go
*before* the subcommand name, e.g. `asteroid-pip --json install requests`.

`watch-sonames.txt` is a snapshot of `ls /lib /usr/lib` on the watch (files,
whatever installed them; subdirectories are not listed), used to decide whether
a wheel's `NEEDED` libraries are actually present. It lives next to the
`asteroid_pip` package: in a checkout that is this directory, which ships one;
a `pip install git+…` has none until `asteroid-pip snapshot-sonames` writes it.
Regenerate it after any opkg changes.

### The ABI gate, and why it exists

A piwheels wheel is built against Raspberry Pi OS, not AsteroidOS. It's
usable when its compiled extension needs only libc/libm/libpthread and
libraries the watch already has (`libffi.so.8`, `libssl.so.3`, `libz.so.1`,
...), and it's **not** usable when it needs a Debian/Raspberry Pi OS system
library the opkg feed doesn't carry — the canonical example being `numpy`,
which needs `libopenblas.so.0`, absent from this image entirely.

Rather than find that out from an `ImportError` after pushing 6 MB of wheel
to the device over USB, the gate runs `readelf -d` on every `.so` inside a
wheel *before* transfer, and refuses if any `NEEDED` soname isn't in
`watch-sonames.txt`. It also runs `readelf -V` and refuses if the highest
`GLIBC_x.y` symbol referenced exceeds the watch's installed glibc — this
catches the same class of problem as the opkg `libc6` floor issue in Part 1,
but for piwheels wheels, and protects against piwheels itself moving to a
newer glibc baseline in the future.

### Manually, without the tool

```sh
# on the host:
python3 -m pip download --only-binary=:all: \
  --extra-index-url https://www.piwheels.org/simple \
  --python-version 3.13 --implementation cp \
  --abi cp313 --abi abi3 --abi none \
  --platform linux_armv7l --platform manylinux2014_armv7l --platform manylinux_2_17_armv7l \
  -d ./wheels <package>

# for each .whl with a compiled extension, check it before pushing:
unzip -l ./wheels/<name>.whl | grep '\.so$'
readelf -d <extracted .so>   # NEEDED sonames — compare against watch-sonames.txt
readelf -V <extracted .so>   # highest GLIBC_x.y — must be <= the watch's glibc

# push and install offline:
adb shell 'sudo -u ceres -H mkdir -p /home/ceres/wheels'
adb push ./wheels/*.whl /tmp/
adb shell 'mv /tmp/*.whl /home/ceres/wheels/ && chown ceres:ceres /home/ceres/wheels/*.whl'
adb shell 'sudo -u ceres -H python3 -m pip install --user --no-index \
  --find-links /home/ceres/wheels --only-binary=:all: <package>'
adb shell 'rm -rf /home/ceres/wheels'
```

## Known-good packages

Verified installing **and** functionally exercising (not just importing) on
the live watch. Pinned with notes in
[`requirements-known-good.txt`](requirements-known-good.txt).

| Package | Source | Verified with |
|---|---|---|
| `requests` (+ `urllib3`, `certifi`, `idna`, `charset-normalizer`) | PyPI | import |
| `bleak` 0.18.1 | PyPI | import (install proof only; needs D-Bus permissions to be useful) |
| `msgpack` | piwheels | `packb`/`unpackb` round-trip |
| `cffi` (+ `pycparser`) | piwheels / PyPI | `FFI().cdef()` + `dlopen(None)` |
| `cryptography` | piwheels | `Fernet` encrypt/decrypt round-trip |
| `numpy` | — | **refused by the gate** — needs `libopenblas.so.0`, not on this image |

`bleak`'s PyPI-latest release (3.0.2) is currently unresolvable: it declares
`dbus-fast>=1.83.0`, and no such version exists on PyPI (latest is 1.17.0).
`pip` correctly backtracks to 0.18.1; this isn't a mistake, don't chase a
newer bleak without checking PyPI first.

## What this tool deliberately doesn't do

- **Build anything on the watch.** There's no compiler; every install must
  already be a wheel.
- **Trust piwheels more than it deserves.** It's a third-party rebuild
  service, not upstream-signed. Pin versions (and hashes, where it matters)
  in `requirements-known-good.txt` regardless of which index a wheel came
  from.
- **Cross-build wheels itself.** For a package the gate refuses (like
  `numpy`), the next step is cross-compiling against a snapshot of the
  watch's `/usr/include/python3.13` and `/usr/lib/python3.13` with an ARM
  cross toolchain (e.g. `crossenv`) — out of scope for this tool.
- **Manage Wi-Fi or opkg feed configuration.** Those are general
  AsteroidOS device-setup concerns, not specific to installing pip packages.
