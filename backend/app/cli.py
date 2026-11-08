"""Administration commands: `python -m app.cli <command>` (`frameflow <command>` in Docker).

backup [--artwork]      make a backup now (works while FrameFlow runs)
backups                 list backups
restore FILE [--yes]    restore a backup (FrameFlow must be stopped)
pair                    print a one-time code to pair a LAN device
devices                 list paired devices
revoke DEVICE_ID        unpair a device
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from app.core.config import Settings, get_settings
from app.db.session import create_engine, create_session_factory, run_migrations
from app.services import backup
from app.services.devices import DeviceRegistry


def _size(value: int) -> str:
    amount = float(value)
    for unit in ("B", "KB", "MB"):
        if amount < 1024:
            return f"{amount:.0f} {unit}" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} GB"


async def _with_registry(settings: Settings, action: str, device_id: str | None = None) -> int:
    await asyncio.to_thread(run_migrations, settings.resolved_database_url)
    engine = create_engine(settings.resolved_database_url)
    registry = DeviceRegistry(create_session_factory(engine))
    try:
        if action == "pair":
            code, expires = await registry.create_code()
            print(f"Pairing code: {code}")
            print(f"Enter it on the device within 10 minutes (until {expires:%H:%M} UTC).")
            if not settings.enable_lan_access:
                print("Note: LAN access is off (ENABLE_LAN_ACCESS=false), so nothing can pair.")
        elif action == "devices":
            devices = await registry.list()
            if not devices:
                print("No paired devices.")
            for device in devices:
                seen = f"{device.last_seen_at:%Y-%m-%d %H:%M}" if device.last_seen_at else "never"
                print(f"{device.id}  {device.name}  last seen {seen}  {device.last_address or ''}")
        elif action == "revoke" and device_id:
            await registry.revoke(device_id)
            print("Device unpaired.")
    finally:
        await engine.dispose()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frameflow", description="FrameFlow administration")
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("backup", help="make a backup now")
    make.add_argument("--artwork", action="store_true", help="include the artwork cache")
    commands.add_parser("backups", help="list backups")
    restore = commands.add_parser("restore", help="restore a backup (stop FrameFlow first)")
    restore.add_argument("file", type=Path)
    restore.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    commands.add_parser("pair", help="print a one-time LAN pairing code")
    commands.add_parser("devices", help="list paired devices")
    revoke = commands.add_parser("revoke", help="unpair a device")
    revoke.add_argument("device_id")
    args = parser.parse_args(argv)
    settings = get_settings()

    try:
        if args.command == "backup":
            made = backup.create_backup(settings, include_artwork=args.artwork)
            print(f"Created {settings.backups_dir / made.name} ({_size(made.size_bytes)})")
            print("It contains watch history and tracker credentials. Keep it private.")
        elif args.command == "backups":
            found = backup.list_backups(settings)
            if not found:
                print(f"No backups in {settings.backups_dir}")
            for item in found:
                print(
                    f"{item.name}  {_size(item.size_bytes)}  {', '.join(item.includes)}  "
                    f"FrameFlow {item.app_version or '?'}"
                )
        elif args.command == "restore":
            archive = args.file
            if not archive.is_file() and (settings.backups_dir / archive.name).is_file():
                archive = settings.backups_dir / archive.name
            if not args.yes:
                print(
                    f"This replaces the database and torrent state in {settings.data_dir}\n"
                    "with the backup's. The current files are moved aside, not deleted."
                )
                if input("Type 'restore' to continue: ").strip() != "restore":
                    print("Cancelled.")
                    return 1
            aside = backup.restore_backup(settings, archive)
            print(f"Restored. The previous data is in {aside}")
        else:
            return asyncio.run(
                _with_registry(settings, args.command, getattr(args, "device_id", None))
            )
    except backup.BackupError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
