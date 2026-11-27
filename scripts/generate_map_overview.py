"""Capture the low-zoom organ tiles from a verified public reader."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen


MAX_TILE_BYTES = 512 * 1024
TILE_TYPE = "application/vnd.mapbox-vector-tile"


def generate(origin: str, release: str, output: Path) -> Path:
    source = urlsplit(origin)
    if (not source.hostname or source.username or source.password or source.query or source.fragment
            or source.path not in {"", "/"}
            or (source.scheme != "https" and not (source.scheme == "http" and source.hostname in {"127.0.0.1", "::1"}))
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", release)):
        raise ValueError("Supply a verified HTTPS or loopback HTTP reader and its release")
    base = origin.rstrip("/")

    def read(path, content_type):
        url = base + path
        request = Request(url, headers={"Accept": content_type, "Cache-Control": "no-cache"})
        with urlopen(request, timeout=20) as response:
            if response.url != url or response.headers.get_content_type() != content_type:
                raise ValueError(f"Unexpected reader response for {path}")
            body = response.read(MAX_TILE_BYTES + 1)
            if not body or len(body) > MAX_TILE_BYTES:
                raise ValueError(f"Invalid overview response size for {path}")
            return body

    def snapshot():
        context = json.loads(read("/api/release-context", "application/json"))
        digest = context.get("readSnapshot")
        if (context.get("dataProfile") != "pod-1.5-public" or context.get("readOnly") is not True
                or context.get("releaseVersion") != release or not re.fullmatch(r"[0-9a-f]{64}", digest or "")):
            raise ValueError("Unexpected public reader or release snapshot")
        return digest

    digest = snapshot()
    query = urlencode({
        "precision": "all", "release": release, "markers": 2, "density": 2, "snapshot": digest,
    })
    output.mkdir(parents=True, exist_ok=True)
    target = output / digest
    if target.exists():
        raise FileExistsError(target)
    with TemporaryDirectory(prefix=".map-overview-", dir=output) as temporary:
        stage = Path(temporary) / digest
        for zoom in range(4):
            for column in range(2 ** zoom):
                directory = stage / str(zoom) / str(column)
                directory.mkdir(parents=True)
                for row in range(2 ** zoom):
                    tile = read(f"/api/map/tiles/{zoom}/{column}/{row}.mvt?{query}", TILE_TYPE)
                    (directory / f"{row}.mvt").write_bytes(tile)
        if snapshot() != digest:
            raise ValueError("The reader changed snapshots during overview capture")
        stage.rename(target)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(generate(args.origin, args.release, args.output))


if __name__ == "__main__":
    main()
