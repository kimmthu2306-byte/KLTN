"""Seed loading for Chapter 4 command-line scripts."""

from __future__ import annotations

from pathlib import Path

import yaml


def load_seed(settings_path: str | Path) -> int:
    path = Path(settings_path)
    if not path.is_file():
        raise FileNotFoundError(f"Settings file not found: {path}")
    settings = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    seed = settings.get("seed", 42)
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError(f"Seed in {path} must be an integer.")
    if seed < 0 or seed > 2**32 - 1:
        raise ValueError(f"Seed in {path} is outside 0..2**32-1.")
    return seed
