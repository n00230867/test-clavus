
from __future__ import annotations

"""Clavus CLI commands: restore, open."""

import argparse
import sys
import time
from pathlib import Path

from clavus.helpers import (
    get_store_and_project,
    resolve_snapshot,
    get_projects_dir,
)


def cmd_restore(args: argparse.Namespace) -> None:
    """Restore a snapshot's .als file from the stored raw bytes."""
    store, proj = get_store_and_project()

    if args.hash:
        hash_str = resolve_snapshot(store, args.hash)
        if not hash_str:
            print(f"-- Could not resolve '{args.hash}'")
            sys.exit(1)
    else:
        hash_str = store.read_ref("HEAD")
        if not hash_str:
            print("-- No snapshots to restore from.")
            sys.exit(1)

    snap = store.load_snapshot(hash_str)
    if not snap:
        print(f"-- Snapshot not found: {hash_str}")
        sys.exit(1)

    if not snap.als_hash:
        print(f"-- Snapshot {snap.short_hash()} has no raw .als backup.")
        print("   Only snapshots created after the restore feature was built")
        print("   store raw .als data. Create a fresh snapshot first.")
        sys.exit(1)

    raw_als = store.get_object(snap.als_hash)
    if not raw_als:
        print(f"-- Raw .als data missing for snapshot {snap.short_hash()}.")
        print(f"   Looked for blob: {snap.als_hash[:16]}...")
        sys.exit(1)

    als_path = Path(proj.root_als)
    if not als_path.exists():
        print(f"-- Project .als file not found at {als_path}")
        sys.exit(1)

    snap_time = time.strftime(
        "%Y-%m-%d %H:%M",
        time.localtime(snap.timestamp),
    )

    # Prepare a unique backup filename for this restore.
    backup_stamp = time.strftime("%Y%m%d-%H%M%S")
    bak_path = als_path.with_name(
        f"{als_path.stem}.before-restore-{backup_stamp}{als_path.suffix}"
    )

    counter = 1
    while bak_path.exists():
        bak_path = als_path.with_name(
            f"{als_path.stem}.before-restore-{backup_stamp}-{counter}{als_path.suffix}"
        )
        counter += 1

    print(f"[note] Restore snapshot: {snap.short_hash()}")
    print(f"   Message: {snap.message}")
    print(f"   Captured: {snap_time}")
    print(f"   Tracks: {snap.track_count}  BPM: {snap.bpm}")
    print(f"   Will overwrite: {als_path}")
    print()
    print("[WARN] This will overwrite your current .als file.")
    print("   A separate backup of the current file will be saved as:")
    print(f"   {bak_path}")
    print()

    if not args.yes:
        confirm = input("  Continue? (y/N): ").strip().lower()
        if confirm != "y":
            print("-- Restore cancelled.")
            return

    # Back up the current .als file before restoring.
    try:
        bak_path.write_bytes(als_path.read_bytes())
    except OSError as exc:
        print(f"-- Could not create backup: {exc}")
        print("-- Restore cancelled; your current project was not changed.")
        sys.exit(1)

    print(f"[ok] Current .als backed up to: {bak_path}")

    # Restore the selected snapshot.
    try:
        als_path.write_bytes(raw_als)
    except OSError as exc:
        print(f"-- Could not write restored .als file: {exc}")
        print(f"-- Your previous project is preserved in: {bak_path}")
        sys.exit(1)

    print(
        f"[ok] Restored {als_path.name} "
        f"to snapshot {snap.short_hash()}"
    )
    print(f"   '{snap.message}' — from {snap_time}")

    # Update HEAD to point at the restored snapshot.
    store.update_ref("HEAD", hash_str)
    store.set_project_head(proj, hash_str, source="restore-cli")

    print(f"   HEAD updated to {snap.short_hash()}")


def cmd_open(args: argparse.Namespace) -> None:
    """Open the latest (or specified) .als snapshot in Ableton Live."""
    import subprocess as sp
    import platform

    store, proj = get_store_and_project()

    # Resolve snapshot hash.
    if args.hash:
        hash_str = resolve_snapshot(store, args.hash)
        if not hash_str:
            print(f"-- Could not resolve '{args.hash}'")
            sys.exit(1)
    else:
        hash_str = proj.head
        if not hash_str:
            print("-- No snapshots. Push from another machine or take a snapshot first.")
            sys.exit(1)

    snap = store.load_snapshot(hash_str)
    if not snap:
        print(f"-- Snapshot not found: {hash_str}")
        sys.exit(1)

    if not snap.als_hash:
        print(f"-- Snapshot {snap.short_hash()} has no .als backup.")
        sys.exit(1)

    raw_als = store.get_object(snap.als_hash)
    if not raw_als:
        print("-- .als blob missing. Try pulling again to fetch it.")
        sys.exit(1)

    # Determine output path.
    project_name = proj.name
    if args.output:
        out_path = Path(args.output)
    else:
        project_dir = get_projects_dir() / project_name
        als_project = project_dir / f"{project_name} Project"
        out_path = als_project / f"{project_name}.als"

    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Create Ableton project folder structure.
    (out_path.parent / "Samples").mkdir(exist_ok=True)
    (out_path.parent / "Backup").mkdir(exist_ok=True)
    (out_path.parent / "Ableton Project Info").mkdir(exist_ok=True)

    # Materialize audio samples into the project folder.
    sample_written = 0

    if snap.sample_hashes:
        import gzip as _gzip
        import re as _re

        xml = _gzip.decompress(raw_als).decode(
            "utf-8",
            errors="replace",
        )

        als_relpaths: dict[str, str] = {}

        for match in _re.finditer(
            r'<RelativePath\s+Value="([^"]+)"',
            xml,
        ):
            relpath = match.group(1)
            filename = (
                relpath.rsplit("/", 1)[-1]
                .rsplit("\\", 1)[-1]
            )

            if filename not in als_relpaths:
                als_relpaths[filename] = relpath

        base_dir = out_path.parent

        for sample_hash in snap.sample_hashes:
            filename = store.get_sample_filename(sample_hash)

            relpath = (
                als_relpaths.get(filename)
                or store.get_sample_relpath(sample_hash)
                or ""
            )

            if filename and store.has_object(sample_hash):
                try:
                    store.materialize_sample(
                        sample_hash,
                        base_dir,
                        filename,
                        relpath,
                    )
                    sample_written += 1
                except Exception:
                    pass

    # Write the original .als data without rewriting its paths.
    out_path.write_bytes(raw_als)

    print(f"[ok] {project_name}.als -> {out_path}")
    print(
        f"   Snapshot: {snap.short_hash()} "
        f"— {snap.message or '(no message)'}"
    )
    print(f"   {snap.track_count} tracks, {snap.bpm} BPM")

    if sample_written:
        print(
            f"   {sample_written} audio samples -> {out_path.parent}"
        )

    # Launch Ableton.
    system = platform.system()

    if system == "Darwin":
        ableton_path = None

        for candidate in Path("/Applications").glob(
            "Ableton Live*.app"
        ):
            ableton_path = str(candidate)
            break

        if ableton_path:
            result = sp.run([
                "open",
                "-a",
                ableton_path,
                str(out_path),
            ])

            if result.returncode == 0:
                print("   [ok] Launched Ableton Live")
            else:
                print(
                    f"   [WARN] Ableton returned exit code "
                    f"{result.returncode}"
                )
                print(f"      Open manually: {out_path}")
        else:
            print("   [WARN] Ableton Live not found in /Applications")

    elif system == "Windows":
        sp.run(["start", "", str(out_path)], shell=True)
        print("   [ok] Opened .als with default app")

    else:
        print(f"   Open manually: {out_path}")

    if sample_written:
        print()
        print(
            "   [TIP] If samples show as offline, point Ableton "
            "at any one of them."
        )
