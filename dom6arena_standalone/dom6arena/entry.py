"""Single entry point for the frozen GUI and console executables.

Without arguments the config window opens.  ``--build [config]`` runs the
arena build in the current console (the GUI starts the separate
``Dom6ArenaBuild.exe`` that way, because the build asks about battle reports
on stdin), and ``--cli ...`` exposes the ``python -m dom6arena`` command line
unchanged.  The windowed ``Dom6Arena.exe`` forwards ``--build`` / ``--cli``
to its console twin so a direct invocation still works.
"""

from __future__ import annotations

import subprocess
import sys

from . import config


def _forward_to_build_exe(argv: list[str]) -> bool:
    """Send ``--build`` / ``--cli`` from the windowed GUI to its console twin.

    ``Dom6Arena.exe`` is built with the Windows GUI subsystem, so it has no
    attached console; a direct ``--build`` would run invisibly.  When the
    console build exe sits next to it, start that instead.  The console exe
    itself is recognized by name and never forwards recursively.
    """
    if not getattr(sys, 'frozen', False):
        return False
    if not argv or argv[0] not in ('--build', '--cli'):
        return False
    build = config.sibling_exe('Dom6ArenaBuild.exe')
    if build is None:
        return False
    own = config.exe_path()
    if own is not None and own.name.lower() == build.name.lower():
        return False
    # The companion path is absolute. Inherit the caller's working directory
    # so relative config and scenario arguments keep their meaning.
    kwargs = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = subprocess.CREATE_NEW_CONSOLE
    subprocess.Popen([str(build), *argv], **kwargs)
    return True


def _is_console_build_exe() -> bool:
    own = config.exe_path()
    return own is not None and own.name.lower() == 'dom6arenabuild.exe'


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if _forward_to_build_exe(argv):
        return 0
    if (getattr(sys, 'frozen', False) and argv
            and argv[0] in ('--build', '--cli')
            and not _is_console_build_exe()):
        # The windowed exe has no console and the console twin is missing.
        from tkinter import messagebox
        messagebox.showerror(
            '缺少 Dom6ArenaBuild.exe',
            'Dom6Arena.exe 是无控制台界面，--build / --cli 需要同目录的 '
            'Dom6ArenaBuild.exe。请重新运行 build_exe.py。')
        return 1
    config.ensure_runtime_assets()

    if argv and argv[0] == '--build':
        from . import arena_build
        arena_build.main(argv[1] if len(argv) > 1 else config.CONFIG_PATH)
        return 0
    if argv and argv[0] == '--cli':
        from . import cli
        return cli.main(argv[1:])
    from . import arena_gui
    arena_gui.main(argv)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
