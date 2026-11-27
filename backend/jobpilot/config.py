"""Settings. Fails closed: an unknown SAFETY_MODE raises instead of silently relaxing."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

VALID_MODES = ("baseline", "hardened")


@dataclass(frozen=True)
class Settings:
    safety_mode: str = "hardened"
    egress_allowlist: tuple = ("localhost", "127.0.0.1")
    audit_dir: Path = Path("./traces")

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        env = os.environ if env is None else env
        mode = env.get("SAFETY_MODE", "hardened").strip().lower()
        if mode not in VALID_MODES:
            raise ValueError(f"SAFETY_MODE must be one of {VALID_MODES}, got {mode!r}")
        raw = env.get("EGRESS_ALLOWLIST", "localhost,127.0.0.1")
        allow = tuple(h.strip().lower() for h in raw.split(",") if h.strip())
        return cls(mode, allow, Path(env.get("AUDIT_DIR", "./traces")))
