"""Build the release files into dist/.

    python tools/build_release.py 0.2.0

dist/
  module.json                      the manifest Foundry installs from; "download" points at this version's zip
  georgios-scribbler.zip            the Foundry module
  georgios-scribbler-companion.zip  the companion source the installer fetches
  install.ps1                      the installer, also run as: irm .../install.ps1 | iex
  Setup-GeorgiosScribbler.cmd       the double-click installer
  RELEASE_NOTES.md                 the release description

The version must match module/module.json, companion/pyproject.toml and the package's __version__,
so a release can't ship mismatched halves.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
REPO = "https://github.com/XarsEvandor/Georgios-Scribbler"
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".venv", "test", "tests"}


def versions() -> dict[str, str]:
    module = json.loads((ROOT / "module" / "module.json").read_text(encoding="utf-8"))["version"]
    pyproject = re.search(r'^version\s*=\s*"([^"]+)"', (ROOT / "companion" / "pyproject.toml").read_text(encoding="utf-8"), re.M)
    package = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "companion" / "src" / "scribbler" / "__init__.py").read_text(encoding="utf-8"))
    return {"module/module.json": module, "companion/pyproject.toml": pyproject.group(1),
            "companion/src/scribbler/__init__.py": package.group(1)}


def add_tree(zf: zipfile.ZipFile, folder: Path, prefix: str = "") -> None:
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if path.is_dir() or SKIP_DIRS.intersection(rel.parts) or path.suffix == ".pyc":
            continue
        zf.write(path, prefix + rel.as_posix())


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    version = sys.argv[1].lstrip("v")
    wrong = {where: v for where, v in versions().items() if v != version}
    if wrong:
        raise SystemExit(f"Version {version} doesn't match: {wrong}")

    shutil.rmtree(DIST, ignore_errors=True)
    DIST.mkdir()

    manifest = json.loads((ROOT / "module" / "module.json").read_text(encoding="utf-8"))
    manifest["manifest"] = f"{REPO}/releases/latest/download/module.json"
    manifest["download"] = f"{REPO}/releases/download/v{version}/georgios-scribbler.zip"
    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    (DIST / "module.json").write_text(manifest_text, encoding="utf-8")

    # Foundry unpacks this into Data/modules/georgios-scribbler, so module.json sits at the zip's root.
    with zipfile.ZipFile(DIST / "georgios-scribbler.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted((ROOT / "module").rglob("*")):
            rel = path.relative_to(ROOT / "module")
            if path.is_dir() or SKIP_DIRS.intersection(rel.parts) or rel.as_posix() == "module.json":
                continue
            zf.write(path, rel.as_posix())
        zf.writestr("module.json", manifest_text)

    with zipfile.ZipFile(DIST / "georgios-scribbler-companion.zip", "w", zipfile.ZIP_DEFLATED) as zf:
        for name in ("pyproject.toml", "uv.lock"):
            zf.write(ROOT / "companion" / name, f"companion/{name}")
        add_tree(zf, ROOT / "companion" / "src", "companion/src/")

    for name in ("install.ps1", "Setup-GeorgiosScribbler.cmd"):
        # Keep Windows line endings whatever the checkout used.
        text = (ROOT / "installer" / name).read_text(encoding="utf-8").replace("\r\n", "\n").replace("\n", "\r\n")
        (DIST / name).write_bytes(text.encode("utf-8"))

    (DIST / "RELEASE_NOTES.md").write_text(f"""## Install

**1. The companion app (on the GM's Windows PC).** Download **Setup-GeorgiosScribbler.cmd** below and double-click it.
Or paste this into PowerShell:

```powershell
irm {REPO}/releases/latest/download/install.ps1 | iex
```

**2. The Foundry module.** In Foundry's setup screen: Add-on Modules › Install Module, paste this Manifest URL, click Install:

```
{REPO}/releases/latest/download/module.json
```

Enable Georgios Scribbler in your world. The setup wizard opens for the GM and connects everything with one click.

Already installed? Run the installer again to update the companion; Foundry updates the module from the Add-on Modules tab.
""", encoding="utf-8")

    for f in sorted(DIST.iterdir()):
        print(f"{f.stat().st_size:>10,}  {f.name}")


if __name__ == "__main__":
    main()
