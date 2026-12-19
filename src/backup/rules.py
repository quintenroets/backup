import glob
from collections.abc import Iterator

from superpathlib import Path

from .models import Backup, Config, Entries


def create_backups(config: Config, *, sub_check: bool) -> Iterator[Backup]:
    backup_root = Path.cwd() if sub_check else Path("/")
    for sync in config.syncs:
        source = config.source / sync.source
        source = Path.HOME if source == Path("/HOME") else source
        root = source if source.is_relative_to(backup_root) else backup_root
        absolute_rules = {
            path: include
            for include, entries in ((False, sync.excludes), (True, sync.includes))
            for path in flatten(entries, source, source)
        }
        rules = dict(make_relative(absolute_rules | {config.cache: False}, root))
        if root.exists() and any(rules.values()):
            path = sync.dest / root.relative_to(source)
            yield Backup(root, config.dest / path, config.cache / path, rules, config)


def make_relative(rules: dict[Path, bool], root: Path) -> Iterator[tuple[Path, bool]]:
    for path, include in rules.items():
        if root in path.parents:
            yield path.relative_to(root), include
    inherited = (rules[path] for path in (root, *root.parents) if path in rules)
    yield Path(), next(inherited, False)


def flatten(entries: Entries, source: Path, parent: Path) -> Iterator[Path]:
    mappings = (rule if isinstance(rule, dict) else {rule: ()} for rule in entries)
    for rule, content in (item for mapping in mappings for item in mapping.items()):
        for match in find_matches(rule, parent):
            path = source / match.resolve().relative_to(source.resolve())
            yield from flatten(content, source, path) if content else (path,)


def find_matches(pattern: str, parent: Path) -> Iterator[Path]:
    prefix, versioned, suffix = pattern.partition("__VERSION__")
    if versioned:
        candidates = parent.glob(f"{prefix}*{suffix}")
        yield max(candidates, key=lambda path: path.mtime, default=parent / pattern)
    elif glob.has_magic(pattern):
        yield from parent.glob(pattern)
    else:
        yield parent / pattern
