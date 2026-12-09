#!/usr/bin/env python3
"""Generate fusionio.plg from src/, CHANGES.md and drivers.sha256.

Every file in src/ is embedded in the plugin, so the plugin needs no
downloads at boot except the driver itself (which is cached on the flash
drive). The driver is checked against drivers.sha256, which is built into
the plugin: a downloaded or cached driver whose SHA-256 is not the one
listed for the running kernel is never loaded, and a kernel that is not
listed gets no driver at all.

The plugin version is the first "###" heading in CHANGES.md.

    python3 build/make-plg.py                regenerate fusionio.plg
    python3 build/make-plg.py --add out/*.ko pin newly built drivers: add
                                             their SHA-256 to drivers.sha256,
                                             start a new plugin version in
                                             CHANGES.md, then regenerate

Run it after changing anything in src/. The build workflow runs --add for
every driver it publishes, so each new kernel comes with a plugin update.
"""
import argparse
import datetime
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
OUT = ROOT / "fusionio.plg"
CHANGES = ROOT / "CHANGES.md"
DRIVERS = ROOT / "drivers.sha256"

REPO = "LookAtMyC/unraid-fusionio"
PLUGIN_DIR = "/usr/local/emhttp/plugins/fusionio"

# Everything from drivers.sha256 ends up as shell code in the install script,
# so every part of it is validated strictly.
KERNEL = r"[0-9]+\.[0-9]+\.[0-9]+-Unraid"
DRIVER_FILE_RE = re.compile(rf"iomemory-vsl-({KERNEL})\.ko")
DRIVER_LINE_RE = re.compile(rf"([0-9a-f]{{64}})  iomemory-vsl-({KERNEL})\.ko")
PLUGIN_VERSION_RE = re.compile(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}[a-z]?")
UNRAID_VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+([-.][A-Za-z0-9.]+)?")

INSTALL = r"""
REPO="@REPO@"
DIR="/boot/config/plugins/fusionio"
KV="$(uname -r)"
KO="$DIR/iomemory-vsl-$KV.ko"
OWN="$DIR/local/iomemory-vsl-$KV.ko"
URL="https://github.com/$REPO/releases/download/$KV/iomemory-vsl-$KV.ko"

say() { echo "fusionio: $*"; logger -t fusionio "$*"; }

# SHA-256 of the published driver for each Unraid kernel (from drivers.sha256).
# A downloaded or cached driver is loaded only if it matches the entry for the
# running kernel. A kernel that is not listed here gets no driver.
pinned_sha256() {
  case "$1" in
@DRIVERS@
    *) return 1 ;;
  esac
}

sha256_of() { sha256sum "$1" | cut -d' ' -f1; }

mkdir -p "$DIR"
ln -sf @PLUGIN_DIR@/scripts/fusionio /usr/local/sbin/fusionio

if ! lsmod | grep -q '^iomemory_vsl'; then
  if [ -f "$OWN" ]; then
    # A driver you built yourself with build/build.sh and copied to the flash drive.
    say "loading your own driver build $OWN (it is not checked against the published builds)"
    MOD="$OWN"
  elif ! WANT="$(pinned_sha256 "$KV")"; then
    say "this plugin version has no driver for kernel $KV."
    say "update the plugin (Plugins > Check for updates). Drivers for a new Unraid release are added about a day after it comes out."
    say "a driver you built yourself goes in $DIR/local/"
    exit 0
  else
    if [ -f "$KO" ] && [ "$(sha256_of "$KO")" != "$WANT" ]; then
      mv -f "$KO" "$KO.bad"
      say "cached driver $KO is not the published build for kernel $KV; moved it to $KO.bad (your own builds go in $DIR/local/)"
    fi
    if [ ! -f "$KO" ]; then
      say "downloading driver for kernel $KV"
      ok=""
      for try in 1 2 3 4 5; do
        if wget -q -T 15 -O "$KO.part" "$URL"; then
          ok=1; break
        fi
        sleep 5
      done
      if [ -z "$ok" ]; then
        rm -f "$KO.part"
        say "could not download the driver for kernel $KV (no network?). It is tried again at the next boot."
        exit 0
      fi
      if [ "$(sha256_of "$KO.part")" != "$WANT" ]; then
        rm -f "$KO.part"
        say "downloaded driver does not match the checksum in this plugin, not loading it"
        exit 0
      fi
      mv -f "$KO.part" "$KO"
    fi
    MOD="$KO"
  fi

  # Drop drivers built for other kernels (left over from earlier Unraid versions).
  find "$DIR" -maxdepth 1 \( -name 'iomemory-vsl-*.ko' -o -name 'iomemory-vsl-*.ko.bad' \) \
    ! -name "iomemory-vsl-$KV.ko*" -delete

  if ! insmod "$MOD"; then
    say "loading the driver failed, see: dmesg | grep fio"
    exit 0
  fi
  # give the cards a moment to attach
  for i in $(seq 1 30); do ls /dev/fio[a-z] >/dev/null 2>&1 && break; sleep 1; done
  sleep 2
  say "driver loaded; cards: $(ls /dev/fio[a-z] 2>/dev/null | tr '\n' ' ')"
fi

# apply per-card settings (array/pool mode, auto mount)
/usr/local/sbin/fusionio boot
exit 0
"""

REMOVE = r"""
rm -rf @PLUGIN_DIR@ /usr/local/sbin/fusionio
rm -rf /boot/config/plugins/fusionio
echo "fusionio: plugin removed. The driver stays loaded until the next restart."
"""


def kernel_key(kernel: str) -> tuple:
    return tuple(int(x) for x in kernel.split("-")[0].split("."))


def read_drivers() -> dict:
    """kernel -> sha256, from drivers.sha256 (sha256sum format)."""
    drivers = {}
    for n, line in enumerate(DRIVERS.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        m = DRIVER_LINE_RE.fullmatch(line)
        if not m:
            sys.exit(f"drivers.sha256:{n}: expected '<sha256>  iomemory-vsl-<kernel>.ko', got {line!r}")
        sha, kernel = m.groups()
        if kernel in drivers:
            sys.exit(f"drivers.sha256:{n}: {kernel} is listed twice")
        drivers[kernel] = sha
    return drivers


def write_drivers(drivers: dict) -> None:
    lines = [f"{drivers[k]}  iomemory-vsl-{k}.ko\n" for k in sorted(drivers, key=kernel_key)]
    DRIVERS.write_text("".join(lines), encoding="utf-8", newline="\n")


def read_changes() -> tuple:
    """(plugin version, CHANGES.md text). The version is the first heading."""
    text = CHANGES.read_text(encoding="utf-8")
    m = re.match(r"###(\S+)\n", text)
    if not m or not PLUGIN_VERSION_RE.fullmatch(m.group(1)):
        sys.exit("CHANGES.md must start with '###<version>' (YYYY.MM.DD, or YYYY.MM.DDa for more on one day)")
    return m.group(1), text


def next_version(current: str, today: str) -> str:
    """A version that sorts after `current`: today's date, or the next letter."""
    day, letter = current[:10], current[10:]
    if today > day:
        return today
    if letter == "z":
        sys.exit(f"no plugin version left after {current}")
    return day + (chr(ord(letter) + 1) if letter else "a")


def add_drivers(paths: list) -> None:
    """Pin newly built drivers and start a new plugin version for them."""
    drivers = read_drivers()
    notes = []
    for p in sorted(map(Path, paths), key=lambda p: p.name):
        m = DRIVER_FILE_RE.fullmatch(p.name)
        if not m:
            sys.exit(f"{p}: expected a file named iomemory-vsl-<kernel>.ko")
        kernel = m.group(1)
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        side = p.with_name(p.name + ".sha256")
        if side.exists() and side.read_text(encoding="utf-8").split()[:1] != [sha]:
            sys.exit(f"{p}: SHA-256 {sha} does not match {side.name}")
        unraid = ""
        info = p.with_name(f"iomemory-vsl-{kernel}.txt")
        if info.exists():
            for line in info.read_text(encoding="utf-8").splitlines():
                if line.startswith("unraid_version="):
                    unraid = line.split("=", 1)[1].strip()
        if not UNRAID_VERSION_RE.fullmatch(unraid):
            unraid = ""
        rebuilt = " (new build)" if drivers.get(kernel, sha) != sha else ""
        drivers[kernel] = sha
        where = f"Unraid {unraid} (kernel {kernel})" if unraid else f"kernel {kernel}"
        notes.append((kernel, f"- Driver for {where}{rebuilt}."))
        print(f"pinned {kernel} {sha}")
    if not notes:
        sys.exit("--add: no drivers given")

    current, text = read_changes()
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y.%m.%d")
    version = next_version(current, today)
    entry = "\n".join(note for _, note in sorted(notes, key=lambda n: kernel_key(n[0])))
    CHANGES.write_text(f"###{version}\n{entry}\n\n{text}", encoding="utf-8", newline="\n")
    write_drivers(drivers)
    print(f"plugin version {version}")


def cdata(text: str) -> str:
    assert "]]>" not in text, "file contains ]]>"
    return "<![CDATA[\n" + text.rstrip("\n") + "\n]]>"


def driver_table(drivers: dict) -> str:
    if not drivers:
        sys.exit("drivers.sha256 lists no drivers")
    return "\n".join(f"    {k}) echo {drivers[k]} ;;" for k in sorted(drivers, key=kernel_key))


def fill(s: str, drivers: dict) -> str:
    return (s.replace("@REPO@", REPO)
             .replace("@PLUGIN_DIR@", PLUGIN_DIR)
             .replace("@DRIVERS@", driver_table(drivers)))


def generate() -> None:
    version, changes = read_changes()
    drivers = read_drivers()

    parts = [f"""<?xml version='1.0' standalone='yes'?>
<!-- Generated by build/make-plg.py from src/, CHANGES.md and drivers.sha256. Edit those files, not this one. -->
<!DOCTYPE PLUGIN [
<!ENTITY name      "fusionio">
<!ENTITY author    "LookAtMyC">
<!ENTITY version   "{version}">
<!ENTITY gitURL    "https://github.com/{REPO}">
<!ENTITY pluginURL "https://raw.githubusercontent.com/{REPO}/main/fusionio.plg">
]>

<PLUGIN name="&name;"
        author="&author;"
        version="&version;"
        pluginURL="&pluginURL;"
        support="&gitURL;/issues"
        min="7.1.4"
        icon="bolt">

<CHANGES>
{changes.rstrip(chr(10))}
</CHANGES>
"""]

    for f in sorted(p for p in SRC.rglob("*") if p.is_file()):
        rel = f.relative_to(SRC).as_posix()
        mode = ' Mode="0755"' if rel.startswith("scripts/") else ""
        parts.append(f'<FILE Name="{PLUGIN_DIR}/{rel}"{mode}>\n<INLINE>\n'
                     f'{cdata(f.read_text(encoding="utf-8"))}\n</INLINE>\n</FILE>\n')

    parts.append("<!-- Runs on install and on every boot. -->\n"
                 f'<FILE Run="/bin/bash">\n<INLINE>\n{cdata(fill(INSTALL, drivers))}\n</INLINE>\n</FILE>\n')
    parts.append(f'<FILE Run="/bin/bash" Method="remove">\n<INLINE>\n{cdata(fill(REMOVE, drivers))}\n</INLINE>\n</FILE>\n')
    parts.append("</PLUGIN>\n")

    OUT.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)} (version {version}, {len(drivers)} drivers)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--add", nargs="+", metavar="KO", help="newly built iomemory-vsl-<kernel>.ko files to pin")
    args = ap.parse_args()
    if args.add:
        add_drivers(args.add)
    generate()


if __name__ == "__main__":
    main()
