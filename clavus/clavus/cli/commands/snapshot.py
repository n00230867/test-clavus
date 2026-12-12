
from __future__ import annotations

"""Clavus CLI commands: snapshot, create_snapshot, log, note."""

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Optional

from clavus.helpers import get_store_and_project, get_projects_dir
from clavus.parser import parse_als


def find_project_als(proj) -> Optional[Path]:
    """Find the Ableton project file for the current Clavus project."""

    if proj.root_als:
        als_path = Path(proj.root_als)
        if als_path.is_file():
            return als_path

    candidates = [
        get_projects_dir() / proj.name / f"{proj.name}.als",
        get_projects_dir() / proj.name / f"{proj.name} Project" / f"{proj.name}.als",
    ]

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    return None


def create_snapshot(
    message: str,
    allow_frozen: bool = True
) -> tuple[Optional[str], list[str]]:
    """Create a snapshot without interactive prompts."""

    logs: list[str] = []
    store, proj = get_store_and_project()

    als_path = find_project_als(proj)

    if not als_path:
        logs.append(f"-- Ableton project file not found for {proj.name}")
        return None, logs

    project = parse_als(als_path)

    if not project:
        logs.append("-- Could not parse Ableton project")
        return None, logs

    frozen_count = sum(
        1 for track in project.tracks if track.is_frozen
    )

    if frozen_count:
        if not allow_frozen:
            logs.append(
                f"-- {frozen_count} frozen track(s). "
                "Snapshot cancelled."
            )
            return None, logs

        logs.append(
            f"[WARN] {frozen_count} frozen track(s) detected."
        )

    previous_snapshot = None

    if proj.head:
        previous_snapshot = store.load_snapshot(proj.head)

        current_hash = hashlib.sha256(
            als_path.read_bytes()
        ).hexdigest()

        if previous_snapshot and previous_snapshot.als_hash == current_hash:
            logs.append(
                "[WARN] No changes since the last snapshot."
            )
            return None, logs

        existing_meta = (
            store.objects_dir
            / current_hash[:2]
            / f"{current_hash}.meta"
        )

        if existing_meta.exists():
            existing = store.load_snapshot(current_hash)

            if existing:
                logs.append(
                    f"[WARN] Snapshot {current_hash[:10]} already exists."
                )
                return existing.hash, logs

    snapshot = store.save_snapshot(
        project,
        message=message,
        parent=proj.head,
        tags=[],
    )

    if not snapshot.als_hash:
        logs.append(
            "[WARN] Snapshot saved without an ALS backup."
        )

    store.update_ref("HEAD", snapshot.hash)
    store.set_project_head(
        proj,
        snapshot.hash,
        source="create-snapshot",
    )

    logs.append(
        f"Snapshot {snapshot.short_hash()} — '{snapshot.message}'"
    )

    if previous_snapshot:
        logs.append(
            f"Previous snapshot: {previous_snapshot.short_hash()}"
        )
    else:
        logs.append(
            f"Initial state: {project.track_count} tracks "
            f"at {project.bpm} BPM"
        )

    return snapshot.hash, logs


def cmd_snapshot(args: argparse.Namespace) -> None:
    """Create a snapshot of the current Ableton project."""

    store, proj = get_store_and_project()

    als_path = find_project_als(proj)

    if not als_path:
        print(f"-- Ableton project file not found for {proj.name}")
        sys.exit(1)

    message = (
        getattr(args, "message_flag", None)
        or getattr(args, "message", None)
    )

    if not message:
        try:
            message = input(
                "Snapshot message (or blank to cancel): "
            ).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nSnapshot cancelled.")
            return

        if not message:
            print("Snapshot cancelled.")
            return

    project = parse_als(als_path)

    if not project:
        print("-- Could not parse Ableton project.")
        return

    frozen_count = sum(
        1 for track in project.tracks if track.is_frozen
    )

    if frozen_count:
        if getattr(args, "allow_frozen", False):
            print(
                f"[WARN] {frozen_count} frozen track(s). "
                "Proceeding anyway."
            )
        else:
            print(
                f"[WARN] {frozen_count} frozen track(s) detected."
            )
            print(
                "Unfreeze tracks for better cross-platform compatibility."
            )

            try:
                choice = input("Continue anyway? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print("\nSnapshot cancelled.")
                return

            if choice != "y":
                print("Snapshot cancelled.")
                return

    previous_snapshot = None

    if proj.head:
        previous_snapshot = store.load_snapshot(proj.head)

        current_hash = hashlib.sha256(
            als_path.read_bytes()
        ).hexdigest()

        if previous_snapshot and previous_snapshot.als_hash == current_hash:
            print("[WARN] No changes since the last snapshot.")
            print(
                f"Current snapshot: {previous_snapshot.short_hash()} "
                f"— '{previous_snapshot.message}'"
            )
            return

        existing_meta = (
            store.objects_dir
            / current_hash[:2]
            / f"{current_hash}.meta"
        )

        if existing_meta.exists():
            existing = store.load_snapshot(current_hash)

            if existing:
                print(
                    f"[WARN] Snapshot {current_hash[:10]} "
                    "already exists for this project state."
                )
                return

    notes = getattr(args, "notes", None) or ""

    tags_arg = getattr(args, "tag", None) or ""
    tags = [
        tag.strip()
        for tag in tags_arg.split(",")
        if tag.strip()
    ]

    snapshot = store.save_snapshot(
        project,
        message=message,
        parent=proj.head,
        tags=tags,
        notes=notes,
    )

    store.update_ref("HEAD", snapshot.hash)
    store.set_project_head(
        proj,
        snapshot.hash,
        source="snapshot-cli",
    )

    print(
        f"Snapshot: {snapshot.short_hash()} — "
        f"'{snapshot.message}'"
    )

    if previous_snapshot:
        print(
            f"Previous snapshot: {previous_snapshot.short_hash()}"
        )
    else:
        print(
            f"Initial state: {project.track_count} tracks "
            f"at {project.bpm} BPM"
        )

    if snapshot.has_notes():
        preview = snapshot.notes[:120]
        if len(snapshot.notes) > 120:
            preview += "..."

        print(f"Notes: {preview}")

    print("\nRun 'clavus log' to see your history.")


def cmd_log(args: argparse.Namespace) -> None:
    """Display snapshot history."""

    store, proj = get_store_and_project()

    current_hash = proj.head

    if not current_hash:
        print(
            "[note] No snapshots yet. "
            "Run 'clavus snapshot' to create one."
        )
        return

    count = 0
    limit = getattr(args, "limit", None) or 20
    verbose = getattr(args, "verbose", False)

    print(f"Snapshot history for '{proj.branch}'")
    print()

    if getattr(args, "graph", False):
        branch_refs = {"HEAD": current_hash}

        if store.refs_dir.exists():
            for ref_file in store.refs_dir.glob("heads/*"):
                branch_refs[ref_file.name] = (
                    ref_file.read_text().strip()
                )

        all_snapshots = {}

        for branch_hash in branch_refs.values():
            h = branch_hash

            while h and h not in all_snapshots:
                snapshot = store.load_snapshot(h)

                if not snapshot:
                    break

                all_snapshots[h] = snapshot
                h = snapshot.parent or ""

        sorted_hashes = sorted(
            all_snapshots.keys(),
            key=lambda h: all_snapshots[h].timestamp,
            reverse=True,
        )

        for snapshot_hash in sorted_hashes:
            if count >= limit:
                break

            snapshot = all_snapshots[snapshot_hash]
            count += 1

            timestamp = time.strftime(
                "%Y-%m-%d %H:%M",
                time.localtime(snapshot.timestamp),
            )

            print(
                f"  {snapshot.short_hash()}  {timestamp}"
            )
            print(f"     {snapshot.message}")

            if verbose:
                print(
                    f"     Tracks: {snapshot.track_count} "
                    f"BPM: {snapshot.bpm}"
                )

            if snapshot.has_notes():
                print(f"     Notes: {snapshot.notes[:100]}")

            print()

        if count == 0:
            print("No snapshots found.")

        return

    while current_hash and count < limit:
        snapshot = store.load_snapshot(current_hash)

        if not snapshot:
            break

        is_head = (
            "-> "
            if current_hash == store.read_ref("HEAD")
            else "   "
        )

        timestamp = time.strftime(
            "%Y-%m-%d %H:%M",
            time.localtime(snapshot.timestamp),
        )

        tags = ""

        if snapshot.tags:
            tags = f" [{', '.join(snapshot.tags[:3])}]"

        print(
            f"{is_head}{snapshot.short_hash()}  {timestamp}"
        )
        print(f"   {snapshot.message}{tags}")

        if verbose:
            print(
                f"   Tracks: {snapshot.track_count} "
                f"BPM: {snapshot.bpm}"
            )

        if snapshot.has_notes():
            print(f"   Notes: {snapshot.notes[:100]}")

        current_hash = snapshot.parent
        count += 1

        if current_hash and count < limit:
            print()

    if current_hash and count >= limit:
        print("\nMore snapshots exist. Use --limit to show more.")


def cmd_note(args: argparse.Namespace) -> None:
    """Read, write, or append notes to a snapshot."""

    store, proj = get_store_and_project()

    target_hash = getattr(args, "hash", None) or proj.head

    if not target_hash:
        print(
            "-- No snapshot specified. "
            "Create one with 'clavus snapshot' first."
        )
        sys.exit(1)

    snapshot = store.load_snapshot(target_hash)

    if not snapshot:
        print(f"-- Snapshot not found: {target_hash[:8]}")
        sys.exit(1)

    action = getattr(args, "action", None) or "read"

    if action == "read":
        if snapshot.notes:
            print(
                f"Session notes — {snapshot.short_hash()} "
                f"'{snapshot.message}'"
            )
            print(snapshot.notes)
        else:
            print(
                f"No notes for snapshot {snapshot.short_hash()}."
            )

        return

    if action not in ("write", "append"):
        print(f"-- Unknown note action: {action}")
        return

    if getattr(args, "file", None):
        try:
            note_text = Path(args.file).read_text(
                encoding="utf-8"
            )
        except Exception as error:
            print(f"-- Could not read file: {error}")
            sys.exit(1)

    elif getattr(args, "text", None):
        note_text = " ".join(args.text)

    else:
        print("Type your note. Press Ctrl+Z then Enter to finish.")

        try:
            note_text = sys.stdin.read().strip()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return

    if not note_text:
        print("-- Empty note. Nothing changed.")
        return

    if action == "append" and snapshot.notes:
        new_notes = snapshot.notes + "\n\n" + note_text
    else:
        new_notes = note_text

    meta_path = (
        store.objects_dir
        / snapshot.hash[:2]
        / f"{snapshot.hash}.meta"
    )

    try:
        data = json.loads(
            meta_path.read_text(encoding="utf-8")
        )

        data["notes"] = new_notes

        meta_path.write_text(
            json.dumps(data, indent=2, default=str),
            encoding="utf-8",
        )

    except Exception as error:
        print(f"-- Could not update snapshot notes: {error}")
        sys.exit(1)

    snapshot.notes = new_notes

    preview = new_notes[:100]

    if len(new_notes) > 100:
        preview += "..."

    print(
        f"[ok] Note {'appended to' if action == 'append' else 'written for'} "
        f"snapshot {snapshot.short_hash()}"
    )
    print(f"Preview: {preview}")
