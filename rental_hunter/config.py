from __future__ import annotations

import os

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_config(path: str | None = None) -> dict:
    path = path or os.environ.get("RH_CONFIG") or os.path.join(ROOT, "config.yaml")
    with open(path) as f:
        cfg = yaml.safe_load(f)
    total = sum(cfg["weights"].values())
    if total != 100:
        raise ValueError(f"weights in config.yaml must sum to 100 (got {total})")
    return cfg


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()
