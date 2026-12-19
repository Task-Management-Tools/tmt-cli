"""Building blocks for the `tmt` command line.

Each CLI command is a `Command` subclass that declares its own arguments with
plain `argparse` calls and forwards the parsed `args` to a `command_*`
function. `build_parser` assembles them into one `argparse` parser.
"""

import argparse
from abc import ABC, abstractmethod
from dataclasses import dataclass

from internal.context import TMTContext
from internal.formatting import Formatter


class Command(ABC):
    """One leaf CLI command, e.g. `tmt gen`."""

    name: str
    help: str
    formatter_class: type[argparse.HelpFormatter] = argparse.HelpFormatter

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Declare this command's own options and positional arguments."""

    @abstractmethod
    def run(
        self, formatter: Formatter, context: TMTContext, args: argparse.Namespace
    ) -> bool:
        """Run the command. Return whether it succeeded."""


@dataclass
class CommandGroup:
    """A command with its own subcommands, e.g. `tmt verify config`."""

    name: str
    help: str
    dest: str
    subcommand_help: str
    commands: list[Command]
    default: Command | None = None
    """The command run when no subcommand is given."""


def add_commands(
    parser: argparse.ArgumentParser,
    dest: str,
    commands: list[Command | CommandGroup],
    *,
    parents: list[argparse.ArgumentParser],
    default: Command | None = None,
    help: str | None = None,
) -> None:
    """Add `commands` as subcommands of `parser`.

    The chosen `Command` is stored in `args.handler`. Every subparser inherits
    `parents`, so options such as `--color` work after the subcommand too.
    """
    if default is not None:
        parser.set_defaults(handler=default)
    subparsers = parser.add_subparsers(dest=dest, required=default is None, help=help)
    for command in commands:
        if isinstance(command, CommandGroup):
            group_parser = subparsers.add_parser(
                command.name, help=command.help, parents=parents
            )
            add_commands(
                group_parser,
                command.dest,
                command.commands,
                parents=parents,
                default=command.default,
                help=command.subcommand_help,
            )
        else:
            command_parser = subparsers.add_parser(
                command.name,
                help=command.help,
                parents=parents,
                formatter_class=command.formatter_class,
            )
            command.add_arguments(command_parser)
            command_parser.set_defaults(handler=command)
