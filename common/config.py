"""Single source of config. Reads assistant.config.yaml; env vars override."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
_NAME = re.compile(r"^[a-z][a-z0-9-]{1,20}$")


@lru_cache
def cfg() -> dict:
    data = yaml.safe_load((ROOT / "assistant.config.yaml").read_text())
    for key in ("app_name", "owner"):
        data[key] = os.environ.get(key.upper(), data[key])
        if not _NAME.match(data[key]):
            raise ValueError(f"{key} must be lowercase letters/digits/hyphens, got {data[key]!r}")
    data["region"] = os.environ.get("AWS_REGION", data["region"])
    return data


def prefix() -> str:
    """Resource name prefix: <app_name>-<owner>."""
    c = cfg()
    return f"{c['app_name']}-{c['owner']}"


def rname(resource: str) -> str:
    return f"{prefix()}-{resource}"


def ssm_agent_param(name: str) -> str:
    c = cfg()
    return f"/{c['app_name']}/{c['owner']}/agents/{name}"


def theme_dir() -> Path:
    return ROOT / "data" / "themes" / os.environ.get("THEME", cfg()["theme"])  # env override read live (tests, students)


def port(name: str) -> int:
    return int(cfg()["ports"][name])
