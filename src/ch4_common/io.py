"""Small input and provenance helpers used by Chapter 4 scripts."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pandas as pd


def configure_utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")


def read_csv(path: str | Path, **kwargs: object) -> pd.DataFrame:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"CSV file not found: {source}")
    options: dict[str, object] = {
        "encoding": "utf-8-sig",
        "low_memory": False,
    }
    options.update(kwargs)
    return pd.read_csv(source, **options)


def sha256_file(path: str | Path) -> str:
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"File not found for SHA-256: {source}")
    digest = hashlib.sha256()
    with source.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
