from collections.abc import Iterator
from operator import attrgetter

from superpathlib import Path

from .models import Backup, Config, Entries


def parse_config(config: Config, backup_root: Path) -> Iterator[Backup]:
    for sync in config.syncs:
        source = config.source / sync.source
        source = Path.HOME if source == Path("/HOME") else source
        root = source if source.is_relative_to(backup_root) else backup_root
        absolute_rules = {
            resolve_pattern(pattern, source): include
            for include, entries in ((False, sync.excludes), (True, sync.includes))
            for pattern in flatten(entries)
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


def flatten(entries: Entries) -> Iterator[Path]:
    for entry in entries:
        items = entry.items() if isinstance(entry, dict) else ((entry, ()),)
        for pattern, content in items:
            for child in flatten(content) if content else (Path(),):
                yield Path(pattern) / child


def resolve_pattern(pattern: Path, source: Path) -> Path:
    path = source
    for part in pattern.parts:
        prefix, versioned, suffix = part.partition("__VERSION__")
        candidates = path.glob(f"{prefix}*{suffix}") if versioned else ()
        path = max(candidates, key=attrgetter("mtime"), default=path / part)
    return source / path.resolve().relative_to(source.resolve())
