"""Verify local exports against the defense index without extracting anything."""
import argparse
import csv
import hashlib
import json
import tarfile
from pathlib import Path
from typing import BinaryIO

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "docs/evidence/2026-12-07-defense-audit.tsv"


def digest(stream: BinaryIO) -> str:
    return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path: Path, manifest: dict) -> int:
    files = {entry["path"]: entry for entry in manifest["files"]}
    receipt = "__export_receipt__.json"
    if len(files) != len(manifest["files"]) or receipt in files:
        raise ValueError("Duplicate or reserved path")
    seen = set()
    with tarfile.open(path, mode="r|gz") as archive:
        for member in archive:
            name = member.name
            if not member.isfile() or name in seen:
                raise ValueError(f"Unexpected member {name}")
            seen.add(name)
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError(name)
            with stream:
                if name == receipt:
                    data = json.load(stream)
                    if any(data[k] != manifest[k] for k in ("files", "raw_bytes", "session")):
                        raise ValueError("Receipt differs from manifest")
                else:
                    entry = files[name]
                    if member.size != entry["bytes"] or digest(stream) != entry["sha256"]:
                        raise ValueError(f"Changed file {name}")
    if seen != set(files) | {receipt} or sum(x["bytes"] for x in files.values()) != manifest["raw_bytes"]:
        raise ValueError("Incomplete export")
    return len(files)


def main(directory: Path) -> None:
    with INDEX.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    for key in ("archive_sha256", "job_uid", "archive_session"):
        if len(rows) != 36 or len({row[key] for row in rows}) != 36:
            raise ValueError(f"Invalid index: {key}")
    paths: dict[int, list[Path]] = {}
    for path in directory.rglob("*.tar.gz"):
        paths.setdefault(path.stat().st_size, []).append(path)
    count = raw = compressed = 0
    for row in rows:
        meta = json.loads((ROOT / row["export_manifest_in_repository"]).read_bytes())
        if (meta["status"] != "PASS" or meta["session"] != row["archive_session"]
                or meta["archive_sha256"] != row["archive_sha256"]
                or meta["archive_bytes"] != int(row["archive_bytes"])):
            raise ValueError(row["archive_session"])
        for candidate in paths.get(meta["archive_bytes"], []):
            with candidate.open("rb") as stream:
                if digest(stream) != meta["archive_sha256"]:
                    continue
            n = verify(candidate, meta)
            count += n
            raw += meta["raw_bytes"]
            compressed += meta["archive_bytes"]
            print(meta["session"], n, meta["archive_sha256"], flush=True)
            break
        else:
            raise FileNotFoundError(f"No matching archive for {meta['session']}")
    print(f"PASS archives={len(rows)} files={count} compressed_bytes={compressed} raw_bytes={raw}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    main(parser.parse_args().directory)

