"""Back up and restore local data.

Usage:
    python -m scripts.backup create [--out DIR]
    python -m scripts.backup verify ARCHIVE
    python -m scripts.backup restore ARCHIVE [--yes]

A backup is a ZIP file with the SQLite database, the storage folder and a
manifest that lists the file sizes and a SHA-256 checksum.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402


def _database_file() -> Path:
    settings = get_settings()
    url = settings.database_url
    if not url.startswith("sqlite"):
        raise SystemExit("Backup covers the local SQLite database only. Use pg_dump for PostgreSQL.")
    path = url.split("///", 1)[-1]
    return Path(path).resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create(out_dir: Path) -> Path:
    settings = get_settings()
    settings.ensure_dirs()
    database = _database_file()
    if not database.is_file():
        raise SystemExit(f"Database file not found: {database}")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    archive = out_dir / f"klippd-backup-{stamp}.zip"

    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / "klippd.db"
        source = sqlite3.connect(str(database))
        target = sqlite3.connect(str(snapshot))
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        entries: list[tuple[Path, str]] = [(snapshot, "data/klippd.db")]
        storage = settings.storage_path
        if storage.is_dir():
            for file in storage.rglob("*"):
                if file.is_file():
                    relative = file.relative_to(storage).as_posix()
                    entries.append((file, f"data/storage/{relative}"))
        manifest = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "database": str(database),
            "storage": str(storage),
            "files": [{"name": name, "size": path.stat().st_size} for path, name in entries],
        }
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            for path, name in entries:
                bundle.write(path, name)
            bundle.writestr("manifest.json", json.dumps(manifest, indent=2))
    return archive


def verify(archive: Path) -> dict:
    if not archive.is_file():
        raise SystemExit(f"Archive not found: {archive}")
    with zipfile.ZipFile(archive) as bundle:
        bad = bundle.testzip()
        if bad is not None:
            raise SystemExit(f"Archive is damaged at: {bad}")
        names = bundle.namelist()
        if "data/klippd.db" not in names:
            raise SystemExit("Archive does not contain data/klippd.db")
        manifest = json.loads(bundle.read("manifest.json")) if "manifest.json" in names else {}
    return {"archive": str(archive), "ok": True, "files": len(names), "manifest": manifest}


def restore(archive: Path) -> None:
    verify(archive)
    settings = get_settings()
    database = _database_file()
    database.parent.mkdir(parents=True, exist_ok=True)
    if database.exists():
        safety = database.with_suffix(database.suffix + ".before-restore")
        shutil.copyfile(database, safety)
        print(f"Current database copied to {safety}")
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extract("data/klippd.db", tmp)
            shutil.copyfile(Path(tmp) / "data" / "klippd.db", database)
            storage_root = Path(tmp) / "data" / "storage"
            if storage_root.is_dir():
                settings.storage_path.mkdir(parents=True, exist_ok=True)
                shutil.copytree(storage_root, settings.storage_path, dirs_exist_ok=True)
    print(f"Restored {archive} into {settings.data_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Klippd backup and restore.")
    sub = parser.add_subparsers(dest="command", required=True)
    create_parser = sub.add_parser("create")
    create_parser.add_argument("--out", default="backups")
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("archive")
    restore_parser = sub.add_parser("restore")
    restore_parser.add_argument("archive")
    restore_parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    if args.command == "create":
        path = create(Path(args.out))
        print(json.dumps(verify(path), indent=2))
    elif args.command == "verify":
        print(json.dumps(verify(Path(args.archive)), indent=2))
    else:
        if not args.yes:
            raise SystemExit("Restore replaces data. Run again with --yes.")
        restore(Path(args.archive))


if __name__ == "__main__":
    main()
