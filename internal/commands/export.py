import argparse
import os
import pathlib

from internal.cli import Command
from internal.formatting import Formatter
from internal.context import TMTContext, JudgeConvention
from internal.exporters import (
    BaseExporter,
    DOMJudgeLegacyExporter,
    CMSTPSExporter,
    CommandExportSummary,
    exporters,
)


def command_export(
    *,
    formatter: Formatter,
    context: TMTContext,
    output_path: str,
    package_format: type[BaseExporter] | None = None,
    force_output: bool,
):
    """Export problem package to a sepcific format."""
    context.log_directory = None

    if package_format is None:
        match context.config.judge_convention:
            case JudgeConvention.ICPC:
                package_format = DOMJudgeLegacyExporter
            case JudgeConvention.CMS:
                package_format = CMSTPSExporter
            case _:
                formatter.println(
                    formatter.ANSI_RED,
                    f"Error: judge convention {context.config.judge_convention} has no default exporter.",
                    formatter.ANSI_RESET,
                )
                return CommandExportSummary(invalid_format=True)

    end_with_slash = output_path.endswith(os.sep)
    output_path = os.path.normpath(os.path.join(os.getcwd(), output_path))
    if end_with_slash and not output_path.endswith(os.sep):
        output_path += os.sep
    return package_format().export(formatter, context, output_path, force_output)


class ExportCommand(Command):
    name = "export"
    help = "Export packages"
    formatter_class = argparse.RawTextHelpFormatter

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "output_path",
            help="Output path of the archive. "
            "If the path is considered a directory, it will be exported to <short_name>.zip inside the directory. "
            "By default, a path ending with a trailing slash and a path that is a directory are considered a directory. "
            "Specifying --explicit-directory disables the second case and the path will always be treated as a file if it has no trailing slash.",
        )
        parser.add_argument(
            "-p",
            "--package",
            help="Specifies package format. "
            "If not set, use default exporter of the judge convention. "
            "Otherwise, must be one of: \n"
            + "".join(f" - {k}: {v.description}\n" for k, v in exporters.items()),
            choices=list(exporters.keys()),
            default=None,
        )
        parser.add_argument(
            "-f",
            "--force",
            action="store_true",
            help="Force overwriting the output file even if it exists.",
        )
        parser.add_argument(
            "-e",
            "--explicit-directory",
            action="store_true",
            help="Prevent outputing into the directory if the path specified is a directory but not specified with trailing slash.",
        )

    def run(
        self, formatter: Formatter, context: TMTContext, args: argparse.Namespace
    ) -> bool:
        package_format = exporters[args.package] if args.package is not None else None

        # `command_export` writes to `output_path` as given, so turn a directory
        # into `<short_name>.zip` inside it here.
        output_path: str = args.output_path
        # UNIX directory
        if output_path.endswith(os.sep):
            output_path += context.config.short_name + ".zip"
        if not args.explicit_directory and (pathlib.Path.cwd() / output_path).is_dir():
            output_path += os.sep + context.config.short_name + ".zip"

        summary = command_export(
            formatter=formatter,
            context=context,
            output_path=output_path,
            package_format=package_format,
            force_output=args.force,
        )
        return bool(summary)
