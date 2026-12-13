"""Native data recovery CLI (describe|check|export|verify|import) for Xuexitong MCP."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat

FORMAT = "xuexitong-mcp-recovery"
VERSION = 1
DEFAULT_STATE = Path("/var/lib/xuexitong-mcp-auth")
DEFAULT_SYSTEMD = Path("/etc/systemd/system")
UNITS = ("xuexitong-mcp.service", "xuexitong-mcp-oauth.service")


def file_digest(path: Path) -> dict:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Expected regular file: {path}")
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"bytes": info.st_size, "sha256": digest}


def check_oauth_db(path: Path, full: bool = False) -> dict:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Expected regular SQLite file: {path}")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        if full and db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Xuexitong OAuth SQLite integrity check failed")
        rows = db.execute("SELECT kind, COUNT(*) FROM oauth GROUP BY kind ORDER BY kind").fetchall()
        return {kind: count for kind, count in rows}


def source_map(state: Path, systemd: Path) -> dict[str, Path]:
    members: dict[str, Path] = {
        "data/oauth.sqlite": state / "oauth.sqlite",
        "config/password": state / "password",
        "config/runtime.env": state / "runtime.env",
        "config/config.json": state / "config.json",
    }
    cookies = state / "session_cookies.json"
    if cookies.exists():
        members["data/session_cookies.json"] = cookies
    for unit in UNITS:
        unit_file = systemd / unit
        if unit_file.exists():
            members[f"deploy/{unit}"] = unit_file
        dropin = systemd / f"{unit}.d"
        if dropin.is_dir():
            for conf in sorted(dropin.glob("*.conf")):
                members[f"deploy/{unit}.d/{conf.name}"] = conf
    return members


def export_bundle(destination: Path, state: Path, systemd: Path) -> dict:
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError("Destination must not already exist")
    members = source_map(state, systemd)
    before = {k: file_digest(v) for k, v in members.items() if k != "data/oauth.sqlite"}
    destination.mkdir(mode=0o700)
    old_umask = os.umask(0o077)
    try:
        db_out = destination / "data/oauth.sqlite"
        db_out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(members["data/oauth.sqlite"].resolve().as_uri() + "?mode=ro", uri=True)) as live:
            with closing(sqlite3.connect(db_out)) as snap:
                live.backup(snap)
                snap.execute("PRAGMA journal_mode=DELETE")
                snap.execute("VACUUM")
        db_out.chmod(0o600)
        oauth_counts = check_oauth_db(db_out, full=True)
        for member, src in members.items():
            if member == "data/oauth.sqlite":
                continue
            target = destination / member
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(src, target)
            target.chmod(0o600)
        after = {k: file_digest(v) for k, v in members.items() if k != "data/oauth.sqlite"}
        if before != after:
            raise ValueError("Xuexitong config changed during export")
        files = {m: file_digest(destination / m) for m in sorted(members)}
        manifest = {"format": FORMAT, "version": VERSION, "oauth": oauth_counts, "files": files}
        mf = destination / "manifest.json"
        mf.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        mf.chmod(0o600)
        return verify_bundle(destination)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    finally:
        os.umask(old_umask)


def verify_bundle(directory: Path) -> dict:
    root = directory.resolve(strict=True)
    if not stat.S_ISDIR(root.lstat().st_mode) or (root.lstat().st_mode & 0o077):
        raise ValueError("Recovery bundle must be a private directory")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT or manifest.get("version") != VERSION:
        raise ValueError("Unsupported Xuexitong recovery manifest")
    actual = sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if not p.is_dir() and p.name != "manifest.json"
    )
    expected = sorted(manifest["files"])
    if actual != expected:
        raise ValueError("Recovery bundle file list mismatch")
    for name in expected:
        item = root / name
        if item.lstat().st_mode & 0o077:
            raise ValueError(f"Recovery member must be private: {name}")
        if file_digest(item) != manifest["files"][name]:
            raise ValueError(f"Checksum mismatch: {name}")
    oauth_counts = check_oauth_db(root / "data/oauth.sqlite", full=True)
    if oauth_counts != manifest.get("oauth"):
        raise ValueError("OAuth counts mismatch")
    return {"verified": True, "self_contained": True, "format": FORMAT, "version": VERSION, "files": len(expected), "oauth": oauth_counts}


def import_bundle(directory: Path, target_state: Path) -> dict:
    report = verify_bundle(directory)
    root = directory.resolve(strict=True)
    target = target_state.resolve()
    if target.exists() and any(target.iterdir()):
        raise ValueError("Target state directory must be empty before importing")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    mapping = {
        "data/oauth.sqlite": "oauth.sqlite",
        "data/session_cookies.json": "session_cookies.json",
        "config/password": "password",
        "config/runtime.env": "runtime.env",
        "config/config.json": "config.json",
    }
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for member in sorted(manifest["files"]):
        rel = mapping.get(member, member)
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copyfile(root / member, dest)
        dest.chmod(0o600)
    return {**report, "imported": True, "destination": str(target)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("describe", "check"):
        p = sub.add_parser(cmd)
        p.add_argument("--state", type=Path, default=DEFAULT_STATE)
        p.add_argument("--systemd", type=Path, default=DEFAULT_SYSTEMD)
    exp = sub.add_parser("export")
    exp.add_argument("directory", type=Path)
    exp.add_argument("--state", type=Path, default=DEFAULT_STATE)
    exp.add_argument("--systemd", type=Path, default=DEFAULT_SYSTEMD)
    ver = sub.add_parser("verify")
    ver.add_argument("directory", type=Path)
    for cmd in ("import", "restore"):
        imp = sub.add_parser(cmd)
        imp.add_argument("directory", type=Path)
        imp.add_argument("target_state", type=Path)
    args = parser.parse_args()
    if args.command == "verify":
        res = verify_bundle(args.directory)
    elif args.command in ("import", "restore"):
        res = import_bundle(args.directory, args.target_state)
    elif args.command == "export":
        res = export_bundle(args.directory, args.state, args.systemd)
    else:
        members = source_map(args.state, args.systemd)
        res = {"format": FORMAT, "version": VERSION, "members": {k: str(v) for k, v in members.items()}}
        if args.command == "check":
            for v in members.values():
                file_digest(v)
            res["oauth"] = check_oauth_db(members["data/oauth.sqlite"])
            res["checked"] = True
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
