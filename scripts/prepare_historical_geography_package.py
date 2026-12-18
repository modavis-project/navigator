#!/usr/bin/env python3
"""Install reviewed historical archives in a new read-only resource directory."""

import argparse
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from navigator_app.historical_archive_package import read_historical_archive_package


DEFAULT_INVENTORY = ROOT / "resources/historical-geography.json"


def prepare_historical_geography(source: Path, target: Path, inventory: Path = DEFAULT_INVENTORY):
    if target.exists() or target.is_symlink():
        raise ValueError(f"Preserve the installed package and prepare a new resource directory: {target}")
    data = json.loads(inventory.read_bytes())
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="historical-package-", dir=target.parent) as temp:
        staging = Path(temp) / "package"
        staging.mkdir()
        for entry in data["archives"]:
            name = entry["file"]
            if not isinstance(name, str) or name in {"", ".", ".."} or Path(name).name != name:
                raise ValueError("An archive filename must be relative to the source directory")
            shutil.copyfile(source / name, staging / name)
        manifest = staging / "manifest.json"
        shutil.copyfile(inventory, manifest)
        package = read_historical_archive_package(manifest, "1.6.0")
        for path in package.paths:
            path.chmod(0o444)
        staging.rename(target)
    return package.edition


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, default=DEFAULT_INVENTORY)
    args = parser.parse_args()
    print(prepare_historical_geography(args.source, args.output, args.inventory))


if __name__ == "__main__":
    main()
