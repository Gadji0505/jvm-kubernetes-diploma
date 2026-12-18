"""Restore the original test binary only in a checkout with no newer build."""
from hashlib import sha256
from pathlib import Path

EXPECTED = "7d6964c3e62e585d6f13e420704d324c2d5afcc980be3f99d3d70ac195ba4350"


def restore(root: Path) -> None:
    source = root / "tests/historical/target-service-0.1.0.jar"
    dest = root / "src/target-service/target" / source.name
    data = source.read_bytes()
    if sha256(data).hexdigest() != EXPECTED:
        raise ValueError("Historical JAR failed its SHA-256 check")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        with dest.open("xb") as output:
            output.write(data)
    if sha256(dest.read_bytes()).hexdigest() != EXPECTED:
        raise FileExistsError("Different build present. Use a separate clean checkout.")
    print("Verified historical JAR", EXPECTED)


if __name__ == "__main__":
    restore(Path(__file__).resolve().parents[1])
