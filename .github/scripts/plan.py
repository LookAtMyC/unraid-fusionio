"""Decide which Unraid kernels still need a driver build.

Reads Unraid's public release list, finds the kernel each release ships
(from its update plugin), and prints a GitHub Actions matrix of kernels
that have no release in this repository yet.

A published driver is never rebuilt or replaced: the plugin pins its SHA-256
(drivers.sha256), so its bytes must never change. Kernels that already have
a release are skipped even when requested. A release whose kernel is missing
from drivers.sha256 means an earlier run published it but could not pin it;
that stops the plan until someone looks at it.

Env:
  REQUESTED   optional, space separated Unraid versions to build
  MIN_VERSION oldest Unraid version to consider (default 6.12.0)
  EXISTING    newline separated release tags that already exist
"""
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

DRIVERS = Path(__file__).resolve().parents[2] / "drivers.sha256"


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "unraid-fusionio-ci"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+([-.][A-Za-z0-9.]+)?$")
KERNEL_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+-Unraid$")
PLUGIN_URL_RE = re.compile(r"^https://(releases|stable|next)\.(dl\.)?unraid\.net/")

requested = os.environ.get("REQUESTED", "").split()
min_version = vtuple(os.environ.get("MIN_VERSION", "6.12.0"))
existing = set(os.environ.get("EXISTING", "").split())

pinned = set(re.findall(r"iomemory-vsl-(\S+-Unraid)\.ko", DRIVERS.read_text(encoding="utf-8")))
unpinned = sorted(t for t in existing if KERNEL_RE.match(t) and t not in pinned)
if unpinned:
    print(f"::error::released but not pinned in drivers.sha256: {' '.join(unpinned)}. "
          "An earlier run published these drivers but did not commit their checksums. "
          "Delete those releases and their tags, then run the workflow again to rebuild them.",
          file=sys.stderr)
    sys.exit(1)

releases = json.loads(get("https://releases.unraid.net/json"))

builds = {}  # kernel -> unraid version (newest release using that kernel)
for r in sorted(releases, key=lambda r: vtuple(str(r.get("version", ""))), reverse=True):
    v = str(r.get("version", ""))
    if not VERSION_RE.match(v):
        print(f"skip {v!r}: unexpected version format", file=sys.stderr)
        continue
    if not PLUGIN_URL_RE.match(str(r.get("plugin_url", ""))):
        print(f"skip {v}: unexpected plugin_url host", file=sys.stderr)
        continue
    if requested and v not in requested:
        continue
    if not requested and vtuple(v) < min_version:
        continue
    try:
        plg = get(r["plugin_url"])
    except Exception as e:  # noqa: BLE001
        print(f"skip {v}: cannot read plugin ({e})", file=sys.stderr)
        continue
    m = re.search(r'<!ENTITY\s+kernel\s+"([^"]+)"', plg)
    if not m:
        print(f"skip {v}: no kernel entity", file=sys.stderr)
        continue
    kernel = m.group(1)
    if not KERNEL_RE.match(kernel):
        print(f"skip {v}: unexpected kernel name {kernel!r}", file=sys.stderr)
        continue
    if kernel in builds:
        continue
    if kernel in existing:
        if requested:
            print(f"skip {v}: kernel {kernel} is already published and is never rebuilt", file=sys.stderr)
        continue
    builds[kernel] = v

matrix = [{"unraid": v, "kernel": k} for k, v in builds.items()]
print(f"to build: {matrix}", file=sys.stderr)
print(json.dumps({"include": matrix}))
