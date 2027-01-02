import os
import shutil

from .base import Language


class JVMLanguage(Language):
    """
    Specifies compilation details of a language targeting JVM.
    """

    @property
    def executable_extension(self) -> str:
        return ".jar"

    def get_execution_command(
        self,
        executable_filename_base: str,
        executable_stack_mib: int,
    ) -> list[str]:
        # Ideally we should (at here) report why the execution fails; now it is caught
        # by the runner instead. It can be a bit confusing, but for most case it should
        # make sense to the user at least.
        java = os.getenv("JAVA", "java")
        java = shutil.which(java) or java
        # Some java environments would fail due to a hard stack limit of 1 GiB
        executable_stack_mib = min(executable_stack_mib, 1024)
        return [
            java,
            f"-Xss{executable_stack_mib}m",
            "-jar",
            executable_filename_base + self.executable_extension,
        ]
