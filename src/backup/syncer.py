from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field, replace
from functools import cache
from typing import TYPE_CHECKING, Self, Unpack

import cli
from package_utils.secrets_ import load_secret
from superpathlib import Path

from .models import RcloneConfig

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Iterable, Iterator

    from cli.commands import RunOptions

    Process = subprocess.CompletedProcess[str]


@dataclass
class Syncer:
    source: Path
    dest: Path
    config: RcloneConfig = field(default_factory=RcloneConfig)
    rules: dict[Path, bool] = field(default_factory=dict)

    def sync(self, **kwargs: Unpack[RunOptions]) -> Process:
        return self.run("sync", "--create-empty-src-dirs", "--progress", **kwargs)

    def list_mtimes(self) -> Iterator[dict[str, str]]:
        args = "lsf", "-R", "--files-only", "--format=pt", "--time-format=unix"
        for directory in (self.source, self.dest):
            output = self.run_rclone(*args, directory, capture_output=True).stdout
            yield dict(line.rsplit(";", 1) for line in output.splitlines())

    def run(self, verb: str, *args: object, **kwargs: Unpack[RunOptions]) -> Process:
        return self.run_rclone(verb, self.source, self.dest, *args, **kwargs)

    def run_rclone(self, *args: object, **kwargs: Unpack[RunOptions]) -> Process:
        options = kwargs | {"input": "\n".join(self.filters), "env": load_rclone_env()}
        return cli.run(*self.generate_command(*args), **options)

    def generate_command(self, *args: object) -> Iterator[object]:
        existing = (path for path in (self.dest, *self.dest.parents) if path.exists())
        root = ":" not in self.dest.parts[0] and not os.access(next(existing), os.W_OK)
        yield "sudo -E rclone --no-update-dir-modtime" if root else "rclone"
        yield from (*args, "--filter-from=-", "--skip-links")
        for name, value in asdict(self.config).items():
            yield f"--{name.replace('_', '-')}={value}"

    @property
    def filters(self) -> Iterator[str]:
        for path in sorted(self.rules, key=lambda path: -len(path.parts)):
            sign = "+" if self.rules[path] else "-"
            pattern = re.escape(str(path)) if path.parts else "**"
            yield from (f"{sign} /{pattern}", f"{sign} /{pattern}/**")

    @property
    def reversed(self) -> Self:
        return replace(self, source=self.dest, dest=self.source)

    def with_paths(self, paths: Iterable[Path]) -> Self:
        return replace(self, rules={Path(): False} | dict.fromkeys(paths, True))


def create_syncer(path: Path) -> Syncer:
    source = Path("/")
    dest = Path(resolve_remote())
    if path.is_relative_to(Path.HOME):
        source = Path.HOME
        dest /= "home"
    return Syncer(source, dest).with_paths([path.relative_to(source)])


@cache
def resolve_remote() -> str:
    return cli.capture_output_lines("rclone listremotes", env=load_rclone_env())[0]


@cache
def load_rclone_env() -> dict[str, str]:
    env = dict(os.environ)
    if env.pop("RCLONE_PASSWORD_COMMAND", None) is not None:
        env["RCLONE_CONFIG_PASS"] = load_secret("rclone")
    return env
