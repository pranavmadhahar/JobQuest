"""Local append-only ledger and lock for the restricted Gmail pilot.

The ledger is intentionally small: one JSON object per line, hash-chained so a
missing/tampered line is detected. It is the authoritative record for confirmed
sends, duplicate run IDs, and uncertain reconciliation. The Gmail state file
remains the enable/disable and recipient record; it is not trusted for caps.

The lock is a local advisory lock (fcntl.flock) on a sibling .lock file. It
serializes the read-validate-intent-send-record sequence for this single-user
pilot. It is not distributed infrastructure.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence


class GmailLedgerError(Exception):
    """Raised when the ledger is unreadable, malformed, or tampered with."""


class GmailLedgerBusy(GmailLedgerError):
    """Raised when another local process holds the ledger lock."""


def gmail_ledger_path(state_path: str | Path) -> Path:
    state = Path(state_path)
    return state.with_name(f"{state.stem}.ledger.jsonl")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _entry_hash(entry: Mapping[str, Any]) -> str:
    payload = {key: value for key, value in entry.items() if key != "hash"}
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


class GmailLedger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = Path(f"{self.path}.lock")

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            raw_lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise GmailLedgerError(f"cannot read Gmail ledger: {exc}") from exc
        entries: list[dict[str, Any]] = []
        previous_hash = "genesis"
        for line_number, line in enumerate(raw_lines, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                raise GmailLedgerError(
                    f"Gmail ledger line {line_number} is not JSON"
                ) from exc
            if not isinstance(entry, dict):
                raise GmailLedgerError(
                    f"Gmail ledger line {line_number} is not an object"
                )
            if entry.get("prev_hash") != previous_hash:
                raise GmailLedgerError(
                    f"Gmail ledger line {line_number} breaks the hash chain"
                )
            if _entry_hash(entry) != entry.get("hash"):
                raise GmailLedgerError(
                    f"Gmail ledger line {line_number} has an invalid hash"
                )
            entries.append(entry)
            previous_hash = entry["hash"]
        return entries

    @contextmanager
    def transaction(
        self, *, exclusive: bool = True, timeout: float = 5.0
    ) -> Iterator["GmailLedger"]:
        lock_fd = os.open(
            self.lock_path, os.O_CREAT | os.O_RDWR, 0o600
        )
        try:
            os.fchmod(lock_fd, 0o600)
        except OSError:
            pass
        deadline = time.monotonic() + timeout
        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        while True:
            try:
                fcntl.flock(lock_fd, flags | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise GmailLedgerBusy(
                        "Gmail ledger is locked by another local process"
                    ) from None
                time.sleep(0.05)
        try:
            yield self
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

    def read(self) -> list[dict[str, Any]]:
        with self.transaction(exclusive=False):
            return self._read_unlocked()

    def read_unlocked(self) -> list[dict[str, Any]]:
        return self._read_unlocked()

    def next_seq_unlocked(self) -> int:
        entries = self._read_unlocked()
        return max((int(entry.get("seq", 0)) for entry in entries), default=0) + 1

    def append_unlocked(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        entries = self._read_unlocked()
        sequence = max((int(item.get("seq", 0)) for item in entries), default=0) + 1
        previous_hash = entries[-1]["hash"] if entries else "genesis"
        record: dict[str, Any] = {
            "seq": sequence,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "prev_hash": previous_hash,
            **dict(entry),
        }
        record["hash"] = _entry_hash(record)
        line = json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
        try:
            fd = os.open(
                self.path,
                os.O_CREAT | os.O_APPEND | os.O_WRONLY,
                0o600,
            )
        except OSError as exc:
            raise GmailLedgerError(f"cannot open Gmail ledger: {exc}") from exc
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        return record

    def confirmed_count(self, entries: Sequence[Mapping[str, Any]] | None = None) -> int:
        if entries is None:
            entries = self.read()
        return sum(
            1
            for entry in entries
            if entry.get("event") in {"sent", "reconciled"}
            and str(entry.get("status")) in {"Sent", "Reconciled"}
        )

    def live_run_count(self, entries: Sequence[Mapping[str, Any]] | None = None) -> int:
        if entries is None:
            entries = self.read()
        run_ids = {
            str(entry.get("run_id"))
            for entry in entries
            if entry.get("run_id")
            and entry.get("event")
            in {"intent", "sent", "uncertain", "reconciled", "denied", "not_required"}
        }
        return len(run_ids)

    def has_run(
        self, run_id: str, entries: Sequence[Mapping[str, Any]] | None = None
    ) -> bool:
        if entries is None:
            entries = self.read()
        return any(str(entry.get("run_id")) == run_id for entry in entries)

    def latest_for_run(
        self, run_id: str, entries: Sequence[Mapping[str, Any]] | None = None
    ) -> dict[str, Any] | None:
        if entries is None:
            entries = self.read()
        matches = [entry for entry in entries if str(entry.get("run_id")) == run_id]
        return dict(matches[-1]) if matches else None

    def disabled(self, entries: Sequence[Mapping[str, Any]] | None = None) -> bool:
        if entries is None:
            entries = self.read()
        return any(entry.get("event") == "disabled" for entry in entries)
