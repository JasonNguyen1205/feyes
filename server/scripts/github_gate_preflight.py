#!/usr/bin/env python3
"""Non-mutating validation for an explicitly configured GitHub Gate deployment."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.github_gate.config import GateConfig, GitHubAppCredentials


def main() -> int:
    env = os.environ
    try:
        if env.get("FEYES_GITHUB_GATE_ENABLED", "false").strip().lower() not in {
            "1", "true", "yes", "on"
        }:
            raise ValueError("FEYES_GITHUB_GATE_ENABLED must be explicitly true for preflight")

        gate = GateConfig.from_env(env)
        GitHubAppCredentials.from_env(env)
        checks = tuple(
            value.strip()
            for value in env.get("FEYES_GITHUB_GATE_REQUIRED_CHECKS", "").split(",")
            if value.strip()
        )
        if not checks or len(checks) != len(set(checks)):
            raise ValueError("required checks must be non-empty and unique")

        data_dir_value = env.get("FEYES_GITHUB_GATE_DATA_DIR", "")
        if not data_dir_value:
            raise ValueError("FEYES_GITHUB_GATE_DATA_DIR is required")
        data_dir = Path(data_dir_value).expanduser()
        data_dir_info = data_dir.lstat()
        if not stat.S_ISDIR(data_dir_info.st_mode):
            raise ValueError("gate data directory must already exist and must not be a symlink")
        if stat.S_IMODE(data_dir_info.st_mode) & 0o077:
            raise ValueError("gate data directory must have mode 0700 or stricter")

        for key in ("FEYES_GITHUB_WEBHOOK_SECRET", "FEYES_GITHUB_APP_PRIVATE_KEY_PEM"):
            file_value = env.get(f"{key}_FILE")
            if file_value:
                path = Path(file_value).expanduser()
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"{key}_FILE must reference a regular non-symlink file")
                if stat.S_IMODE(info.st_mode) & 0o077:
                    raise ValueError(f"{key}_FILE must not be accessible by group or others")

        print(
            "GitHub Gate preflight passed: "
            f"repository={gate.repository_full_name}, PR=#{gate.pull_request_number}, "
            f"checks={len(checks)}, App ID configured, installation configured, "
            "secret files validated; secret values were not displayed."
        )
        return 0
    except Exception as exc:
        print(f"GitHub Gate preflight failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
