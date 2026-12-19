import os
import re
from collections.abc import Iterator
from contextlib import chdir
from sys import executable
from unittest.mock import patch

import cli
import pytest
from rich.text import Text
from superpathlib import Path

from backup import Action, Config, Options, SyncEntry, create_syncer, run
from backup.display import print_changes
from backup.models import Backup, Ignores


@pytest.fixture
def config() -> Iterator[Config]:
    env = {
        "RCLONE_CONFIG": "",
        "RCLONE_CONFIG_BACKUPMASTER_TYPE": "local",
        "RCLONE_PASSWORD_COMMAND": "command",
    }
    with (
        Path.tempdir() as home,
        Path.tempdir() as dest,
        patch.dict(os.environ, env),
        patch.object(Path, "HOME", home.resolve()),
        patch.object(cli, "confirm", autospec=True, side_effect=[False, True]),
        patch("backup.syncer.load_secret", autospec=True, return_value="secret"),
        patch("sys.stdin.isatty", autospec=True, return_value=True),
    ):
        yield Config(Path("/HOME"), dest, [SyncEntry(paths=["", "^.cache"])])


@pytest.mark.parametrize("sub_check", [False, True])
def test_push(config: Config, *, sub_check: bool) -> None:
    source = Path.HOME
    directory = "nested/included/sub/"
    excluded = f"^{directory}exclu*"
    config.syncs[0].paths = [{"nested": ["included"]}, "version-__VERSION__", excluded]
    config.ignores = Ignores(names=["ignored-name.txt"], patterns=["/*.ignored"])
    changes = create_files(config, directory, sub_check=sub_check)
    options = Options(sub_check=sub_check)
    with chdir(source / directory), cli.console.capture() as capture:
        assert sorted(run(config, options)) == sorted(source / path for path in changes)
        assert not run(config, options)
    pushed = {config.dest / path for path, symbol in changes.items() if symbol != "-"}
    assert {path for path in config.dest.rglob("*") if path.is_file()} == pushed
    output = Text.from_ansi(capture.get()).plain
    for path, symbol in changes.items():
        assert re.search(rf"{re.escape(symbol)} \S*{Path(path).name}", output)


def create_files(config: Config, directory: str, *, sub_check: bool) -> dict[str, str]:
    files = {
        directory + "added.txt": "+",
        directory + "modified.txt": "*",
        directory + "deleted.txt": "-",
        "version-10/latest.txt": None if sub_check else "+",
        "version-9/outdated.txt": None,
        "nested/not-included.txt": None,
        directory + "ignored-name.txt": None,
        directory + "pattern.ignored": None,
        directory + "excluded/0.txt": None,
        directory + "git-repository/.git/config": None,
    }
    for path in [path for path, symbol in files.items() if symbol in ("*", "-")]:
        (Path.HOME / path).touch(mtime=1)
    run(config, Options(confirm=False))
    for path, symbol in files.items():
        if symbol == "-":
            (Path.HOME / path).unlink()
        else:
            (Path.HOME / path).touch(mtime=2)
    (Path.HOME / "version-9").touch(mtime=1)
    (Path.HOME / directory / "link.txt").symlink_to("added.txt")
    return {path: symbol for path, symbol in files.items() if symbol}


def test_pull(config: Config) -> None:
    (Path.HOME / "deleted-on-both-sides.txt").touch()
    (Path.HOME / "ignored.txt").touch()
    run(config, Options(confirm=False))
    config.ignores = Ignores(names=["ignored.txt"])
    (config.dest / "deleted-on-both-sides.txt").unlink()
    (Path.HOME / "deleted-on-both-sides.txt").unlink()
    (config.dest / "added.txt").touch()
    (Path.HOME / "unchanged.txt").touch(mtime=60.5)
    (config.dest / "unchanged.txt").touch(mtime=60.5)
    added = Path.HOME / "added.txt"
    assert run(config, Options(action=Action.pull)) == [added]
    assert added.exists()
    assert not run(config, Options(confirm=False))


def test_hidden_changes() -> None:
    changes = {Path(f"{number}.txt"): "+" for number in range(1001)}
    backup = Backup(Path(), Path(), {}, Config(Path(), Path(), []))
    with patch.object(cli.console, "print", autospec=True):
        print_changes((backup, changes), show_diff=False, reverse=False)


def test_import_skips_typer() -> None:
    cli.run(executable, "-c", "import backup, sys; assert 'typer' not in sys.modules")


@pytest.mark.usefixtures("config")
def test_create_syncer() -> None:
    create_syncer(Path.HOME)
