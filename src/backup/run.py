from __future__ import annotations

import fnmatch
import os
import sys
from contextlib import suppress
from typing import TYPE_CHECKING

import cli
from superpathlib import Path

from .models import Action, Ignores, Options
from .parser import parse_config
from .syncer import Syncer

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .models import Backup, Config, Plan

    Entry = Path | os.DirEntry[str]


def run(config: Config, options: Options | None = None) -> list[Path]:
    options = options or Options()
    root = Path.cwd() if options.sub_check else Path("/")
    backups = list(parse_config(config, root))
    reverse = options.action == Action.pull
    if reverse:
        for backup in backups:
            sync_cache(backup)
    plans = create_plans(backups, reverse=reverse)
    confirmed = not options.confirm or any(confirm(plans, reverse=reverse))
    return list(apply(plans, reverse=reverse)) if confirmed else []


def sync_cache(backup: Backup) -> None:
    backup.cache.mkdir(parents=True, exist_ok=True)
    syncer = Syncer(backup.cache, backup.dest, backup.config.rclone, backup.rules)
    location = str(backup.dest).split(":")[-1]
    with cli.console.status(f"Reading remote filesystem at {location}"):
        cache_mtimes, remote_mtimes = syncer.list_mtimes()
    for path in cache_mtimes.keys() - remote_mtimes:
        (backup.cache / path).unlink()
    for path, mtime in remote_mtimes.items() - cache_mtimes.items():
        (backup.cache / path).touch(mtime=int(mtime))


def create_plans(backups: list[Backup], *, reverse: bool) -> list[Plan]:
    plans: list[Plan] = [(backup, {}) for backup in backups]
    scans = ((plan, path) for plan in plans for path in scan_backup(plan[0]))
    for (backup, changes), path in cli.track_progress(scans, "Checking", "Files"):
        mtimes = int((backup.cache / path).mtime), int((backup.source / path).mtime)
        old, new = mtimes[::-1] if reverse else mtimes
        if old != new:
            changes[path] = "-" if not new else "*" if old else "+"
    return [(backup, changes) for backup, changes in plans if changes]


def scan_backup(backup: Backup) -> Iterator[Path]:
    sides = (backup.source, backup.config.ignores), (backup.cache, Ignores())
    for root, ignores in sides:
        rule_paths = {str(root / rule.path) for rule in backup.rules}
        for include in (root / rule.path for rule in backup.rules if rule.include):
            for path in find_files(include, ignores, rule_paths):
                yield Path(path).relative_to(root)


def find_files(entry: Entry, ignores: Ignores, rule_paths: set[str]) -> Iterator[str]:
    path = os.fspath(entry)
    pattern_matches = (fnmatch.fnmatch(path, pattern) for pattern in ignores.patterns)
    if not (entry.name in ignores.names or any(pattern_matches)):
        if entry.is_file():
            yield path
        elif entry.is_dir() and not os.path.exists(f"{path}/.git"):  # noqa: PTH110
            with suppress(PermissionError), os.scandir(path) as children:
                for child in children:
                    if not (child.is_symlink() or child.path in rule_paths):
                        yield from find_files(child, ignores, rule_paths)


def apply(plans: list[Plan], *, reverse: bool) -> Iterator[Path]:
    for backup, changes in plans:
        config = backup.config.rclone
        syncer = Syncer(backup.source, backup.dest, config).with_paths(changes)
        (syncer.reversed if reverse else syncer).sync()
        Syncer(backup.source, backup.cache, config).with_paths(changes).sync()
        yield from (backup.source / path for path in changes)


def confirm(plans: list[Plan], *, reverse: bool) -> Iterator[bool]:
    if plans and sys.stdin.isatty():
        from .display import print_changes  # noqa: PLC0415

        cli.console.rule("Backup")
        for show_diff in (False, True):
            for plan in plans:
                print_changes(plan, show_diff=show_diff, reverse=reverse)
            yield cli.confirm("Pull?" if reverse else "Push?", default=True)
    else:
        yield True
