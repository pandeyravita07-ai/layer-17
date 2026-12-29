"""CLI for setup, start, status, health, backup, restore, and repair."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .config import BridgeConfig
from .server import run_server
from .storage import BridgeStorage


def _cmd_setup(cfg: BridgeConfig) -> int:
    token = cfg.ensure_initialized()
    storage = BridgeStorage(cfg.db_path)
    storage.close()
    print(f"Setup complete (idempotent).")
    print(f"  Data dir : {cfg.data_dir}")
    print(f"  Database : {cfg.db_path}")
    print(f"  Token file: {cfg.token_file} (length={len(token)}, value not printed)")
    return 0


def _cmd_health(cfg: BridgeConfig) -> int:
    url = f"http://{cfg.host}:{cfg.port}/api/v1/health"
    try:
        with urllib.request.urlopen(url, timeout=3.0) as resp:
            print(resp.read().decode("utf-8"))
        return 0
    except (urllib.error.URLError, TimeoutError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


def _cmd_status(cfg: BridgeConfig) -> int:
    print(
        json.dumps(
            {
                "host": cfg.host,
                "port": cfg.port,
                "db_exists": cfg.db_path.exists(),
                "token_file_exists": cfg.token_file.exists(),
                "orchestrator_url": cfg.orchestrator_url or None,
            },
            indent=2,
        )
    )
    return _cmd_health(cfg)


def _cmd_backup(cfg: BridgeConfig, dest: str) -> int:
    storage = BridgeStorage(cfg.db_path)
    try:
        out = storage.backup(Path(dest))
        print(f"Backup written to {out}")
        return 0
    finally:
        storage.close()


def _cmd_restore(cfg: BridgeConfig, src: str) -> int:
    storage = BridgeStorage(cfg.db_path)
    try:
        storage.restore(Path(src))
        print(f"Database restored from {src}")
        return 0
    finally:
        storage.close()


def _cmd_repair(cfg: BridgeConfig) -> int:
    return _cmd_setup(cfg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bridge", description="Orchestrator Bridge CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup")
    sub.add_parser("start")
    sub.add_parser("status")
    sub.add_parser("health")
    sub.add_parser("repair")
    p_bak = sub.add_parser("backup")
    p_bak.add_argument("dest", help="Backup file path")
    p_res = sub.add_parser("restore")
    p_res.add_argument("src", help="Backup file path to restore")

    args = parser.parse_args(argv)
    cfg = BridgeConfig.from_env()

    if args.cmd == "setup":
        return _cmd_setup(cfg)
    if args.cmd == "start":
        run_server(cfg)
        return 0
    if args.cmd == "status":
        return _cmd_status(cfg)
    if args.cmd == "health":
        return _cmd_health(cfg)
    if args.cmd == "backup":
        return _cmd_backup(cfg, args.dest)
    if args.cmd == "restore":
        return _cmd_restore(cfg, args.src)
    if args.cmd == "repair":
        return _cmd_repair(cfg)
    return 1


if __name__ == "__main__":
    sys.exit(main())
