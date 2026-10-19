"""Single-writer, fsynced JSONL journal with a verified SHA-256 hash chain."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import BinaryIO, cast


def canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def mapping(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a JSON object with string keys")
    raw = cast(dict[object, object], value)
    if not all(isinstance(k, str) for k in raw):
        raise ValueError(f"{name} must be a JSON object with string keys")
    return cast(dict[str, object], value)


class Journal:
    """Lock is released by close or process exit; partial records fail closed."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock: BinaryIO | None = None
        self._events: list[dict[str, object]] = []
        self._previous = "0" * 64
        handle = path.with_suffix(path.suffix + ".lock").open("a+b")
        try:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock = handle
            self._load()
        except BaseException:
            handle.close()
            self._lock = None
            raise

    def _load(self) -> None:
        if not self.path.exists():
            return
        data = self.path.read_bytes()
        if data and not data.endswith(b"\n"):
            raise ValueError("Journal ends with a partial record; preserve it for explicit repair")
        for index, line in enumerate(data.splitlines(), start=1):
            try:
                record = mapping(json.loads(line), "journal record")
                if set(record) != {"version", "sequence", "previous", "event", "hash"}:
                    raise ValueError("Journal record schema mismatch")
                expected_hash = record.pop("hash")
                if type(record["version"]) is not int or record["version"] != 1 or type(record["sequence"]) is not int or record["sequence"] != index:
                    raise ValueError("Journal version or sequence mismatch")
                if record["previous"] != self._previous or hashlib.sha256(canonical(record)).hexdigest() != expected_hash:
                    raise ValueError("Journal hash chain mismatch")
                self._events.append(mapping(record["event"], "journal event"))
                self._previous = cast(str, expected_hash)
            except (ValueError, TypeError, UnicodeDecodeError) as exc:
                raise ValueError(f"Invalid journal record {index}: {exc}") from exc

    @property
    def events(self) -> tuple[dict[str, object], ...]:
        # Deep copy prevents a caller from rewriting already verified in-memory events.
        return tuple(mapping(json.loads(canonical(event)), "event") for event in self._events)

    def append(self, event: dict[str, object]) -> None:
        if self._lock is None:
            raise RuntimeError("Journal is closed")
        frozen = mapping(json.loads(canonical(event)), "event")
        record: dict[str, object] = {"version": 1, "sequence": len(self._events) + 1,
                                     "previous": self._previous, "event": frozen}
        digest = hashlib.sha256(canonical(record)).hexdigest()
        record["hash"] = digest
        payload = canonical(record) + b"\n"
        with self.path.open("ab") as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        self._previous = digest
        self._events.append(frozen)

    def close(self) -> None:
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()
