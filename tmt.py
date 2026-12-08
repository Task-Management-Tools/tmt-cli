#!/usr/bin/env python3
import argparse
import os
import sys
import pathlib

from internal import __version__
from internal.cli import CommandGroup, add_commands
from internal.context import TMTContext, find_problem_dir
from internal.commands.gen import GenCommand
from internal.commands.invoke import InvokeCommand
from internal.commands.clean import CleanCommand
from internal.commands.compile import CompileCommand
from internal.commands.export import ExportCommand
from internal.commands.make_public import MakePublicCommand
from internal.commands.verify import (
    VerifyAllCommand,
    VerifyConfigCommand,
    VerifyVerdictsCommand,
)
from internal.exceptions import TMTMissingFileError, TMTInvalidConfigError
from internal.formatting import Formatter, TerminalFormatter, PlainFormatter


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TMT - Task Management Tools")
    parser.add_argument("--color", choices=["always", "auto", "never"], default="auto")
    parser.add_argument(
        "--version",
        action="version",
        version=f"TMT {__version__}",
        help="Show the version of TMT.",
    )

    # Every subcommand accepts `--color` again, so `tmt gen --color=never` works.
    # Its default is SUPPRESS: otherwise the subcommand's default would overwrite
    # a value given before the subcommand, as in `tmt --color=never gen`.
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--color", choices=["always", "auto", "never"], default=argparse.SUPPRESS
    )

    verify_all = VerifyAllCommand()
    add_commands(
        parser,
        "command",
        [
            CompileCommand(),
            GenCommand(),
            InvokeCommand(),
            CleanCommand(),
            ExportCommand(),
            MakePublicCommand(),
            CommandGroup(
                name="verify",
                help="Check issues.",
                dest="issue_class",
                subcommand_help="The issue class to be verified.",
                commands=[verify_all, VerifyVerdictsCommand(), VerifyConfigCommand()],
                default=verify_all,
            ),
        ],
        parents=[shared],
    )
    return parser


def build_formatter(color: str) -> Formatter:
    # forced by args
    if color == "always":
        return TerminalFormatter()
    if color == "never":
        return PlainFormatter()
    # environment variable
    if os.getenv("NO_COLOR") or os.getenv("TERM") == "dumb":
        return PlainFormatter()
    if os.getenv("FORCE_COLOR"):
        return TerminalFormatter()
    # fallback to terminal detection
    if os.isatty(sys.stdout.fileno()):
        return TerminalFormatter()
    return PlainFormatter()


def build_context(formatter: Formatter) -> TMTContext:
    cwd = pathlib.Path.cwd()
    problem_dir = find_problem_dir(cwd)  # TODO specify it in args
    script_dir = str(pathlib.Path(__file__).parent.resolve())
    context = TMTContext(problem_dir, script_dir)

    # This check could be placed inside __init__ of TMTContext and check for certain environments,
    # but ProblemConfig use __post_init__ for verfication and this is the only entry point of every command from the command line,
    # so placing it here kind of also make sense.
    if context.config.tmt_version == "latest":
        formatter.println(
            formatter.ANSI_YELLOW,
            "Warning: In problem.yaml, tmt_version is set to 'latest' in this problem. You should never use 'latest' in non-unit-test problem repositories.",
            formatter.ANSI_RESET,
        )

    return context


def main() -> bool:
    args = build_parser().parse_args()
    formatter = build_formatter(args.color)
    context = build_context(formatter)
    return args.handler.run(formatter, context, args)


if __name__ == "__main__":
    try:
        success = main()
        exit(0 if success else 1)
    except TMTMissingFileError as e:
        print()
        print(e)
        exit(1)
    except TMTInvalidConfigError as e:
        print()
        print(f'Invalid config, at: "{e}"')
        print(e.__cause__)
        exit(1)
