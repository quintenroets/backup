from __future__ import annotations

import fnmatch
import os
import sys
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING

import cli
import orjson
from superpathlib import Path

from .models import Action, Options
from .rules import create_backups
from .syncer import Syncer

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .models import Backup, Config, Plan

    Mtimes = dict[str, int]
    Change = tuple[Path, str]


def run(config: Config, options: Options | None = None) -> list[Path]:
    options = options or Options()
    mtimes_path = Path.HOME / ".cache" / "backup" / config.dest.name / "mtimes.json"
    mtimes = orjson.loads(mtimes_path.byte_content or b"{}")
    reverse = options.action == Action.pull
    find = partial(find_changes, mtimes=mtimes, reverse=reverse)
    backups = create_backups(config, sub_check=options.sub_check)
    plans = [(backup, changes) for backup in backups if (changes := dict(find(backup)))]
    confirmed = not options.confirm or any(confirm(plans, reverse=reverse))
    try:
        return list(apply(plans, mtimes, reverse=reverse)) if confirmed else []
    finally:
        if plans or reverse:
            mtimes_path.json = {key: mtime for key, mtime in mtimes.items() if mtime}


def find_changes(backup: Backup, mtimes: Mtimes, *, reverse: bool) -> Iterator[Change]:
    rules = backup.rules
    local = dict(cli.track_progress(scan_local(backup), "Checking", "Files"))
    scope = os.path.join(backup.source, "")  # noqa: PTH118
    recorded = {key: mtime for key, mtime in mtimes.items() if key.startswith(scope)}
    reference = scan_remote(backup) if reverse else recorded
    agreed = local.items() & reference.items()
    mtimes |= dict.fromkeys(recorded.keys() - reference, 0) | dict(agreed)
    old, new = (local, reference) if reverse else (reference, local)
    for key in {key for key, _ in local.items() ^ reference.items()}:
        path = Path(key)
        lineage = (key, *(str(parent) for parent in path.parents))
        inherited = (rules[ancestor] for ancestor in lineage if ancestor in rules)
        if key in local or (next(inherited) and not path.exists()):
            symbol = "-" if key not in new else "*" if key in old else "+"
            yield path.relative_to(backup.source), symbol


def scan_local(backup: Backup) -> Iterator[tuple[str, int]]:
    rules = backup.rules
    ignores = backup.config.ignores
    roots = (Path(path) for path, include in rules.items() if include)
    entries: list[Path | os.DirEntry[str]] = list(roots)
    while entries:
        entry = entries.pop()
        path = os.fspath(entry)
        matches = (fnmatch.fnmatch(path, pattern) for pattern in ignores.patterns)
        if not (entry.name in ignores.names or any(matches)):
            if entry.is_file():
                yield path, int(entry.stat().st_mtime)
            elif entry.is_dir() and not os.path.exists(f"{path}/.git"):  # noqa: PTH110
                with suppress(PermissionError), os.scandir(path) as children:
                    kept = (child for child in children if not child.is_symlink())
                    entries.extend(child for child in kept if child.path not in rules)


def scan_remote(backup: Backup) -> Mtimes:
    syncer = Syncer(backup.source, backup.dest, backup.config.rclone)
    args = "lsf", "-R", "--files-only", "--format=pt", "--time-format=unix"
    location = str(backup.dest).split(":")[-1]
    with cli.console.status(f"Reading remote filesystem at {location}"):
        output = syncer.run_rclone(*args, backup.dest, capture_output=True).stdout
    lines = (line.rsplit(";", 1) for line in output.splitlines())
    return {str(backup.source / path): int(mtime) for path, mtime in lines}


def apply(plans: list[Plan], mtimes: Mtimes, *, reverse: bool) -> Iterator[Path]:
    for backup, changes in plans:
        syncer = Syncer(backup.source, backup.dest, backup.config.rclone)
        (syncer.reversed if reverse else syncer).with_paths(changes).sync()
        paths = [backup.source / path for path in changes]
        mtimes |= {str(path): int(path.mtime) for path in paths}
        yield from paths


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
