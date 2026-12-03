"""Single entry point for the frozen GUI and console modes.

Without arguments the config window opens.  ``--build [config]`` runs the
arena build, and ``--cli ...`` exposes the ``python -m dom6arena`` command
line unchanged.

The frozen exe is built windowed (no console when double-clicked), so
``--build`` / ``--cli`` attach a console first: the GUI launches itself with
``CREATE_NEW_CONSOLE`` and the child reopens ``CONIN$`` / ``CONOUT$``.
``--keep-open`` makes the build wait for Enter before closing that console.
"""

from __future__ import annotations

import sys

from . import config


def _attach_console() -> bool:
    """Give the windowed exe usable stdin/stdout/stderr and return success.

    A windowed PyInstaller build starts with ``sys.stdin``/``sys.stdout`` set
    to ``None``.  When the GUI starts the build it already requested a new
    console through ``CREATE_NEW_CONSOLE``; a direct ``--build`` invocation
    gets one from ``AllocConsole``.  The console devices are then reopened and
    published as the process standard handles so child processes inherit them.
    """
    if sys.platform != 'win32':
        return True
    try:
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32
        if not kernel32.GetConsoleWindow() and not kernel32.AllocConsole():
            return False
        kernel32.SetConsoleCP(65001)
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleTitleW('Dom6Arena')

        specs = (
            ('stdin', 'CONIN$', 'r', -10),
            ('stdout', 'CONOUT$', 'w', -11),
            ('stderr', 'CONOUT$', 'w', -12),
        )
        for attr, device, mode, std_id in specs:
            stream = getattr(sys, attr)
            if stream is None:
                stream = open(device, mode, encoding='utf-8',
                              errors='replace', buffering=1)
                setattr(sys, attr, stream)
            try:
                handle = msvcrt.get_osfhandle(stream.fileno())
                kernel32.SetStdHandle(std_id, handle)
            except (AttributeError, OSError, ValueError):
                pass
        return True
    except Exception:
        return False


def _run_console(action, keep_open: bool = False) -> int:
    """Run a console mode, turning an unhandled error into a printed traceback.

    The frozen exe is windowed, so PyInstaller would otherwise show its own
    modal "Unhandled exception in script" dialog in addition to the console
    output.  Printing here keeps the build's console the single place to look.
    ``keep_open`` waits for Enter so a console started by the GUI can be read
    after the build exits (without spawning a wrapper ``cmd`` process).
    """
    try:
        code = action()
    except SystemExit as exc:
        code = exc.code
        if code is None:
            code = 0
        elif not isinstance(code, int):
            print(code, file=sys.stderr)
            code = 1
    except BaseException:
        import traceback
        traceback.print_exc()
        code = 1
    if keep_open:
        try:
            input('\n按回车关闭这个窗口...')
        except (EOFError, OSError, KeyboardInterrupt):
            pass
    return code


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    frozen = getattr(sys, 'frozen', False)
    console_mode = bool(argv) and argv[0] in ('--build', '--cli')
    if frozen and console_mode and not _attach_console():
        from tkinter import messagebox
        messagebox.showerror(
            '无法打开控制台',
            '--build / --cli 需要控制台输入输出，但当前进程无法创建控制台。')
        return 1
    if argv and argv[0] == '--build':
        rest = [arg for arg in argv[1:] if arg != '--keep-open']
        keep_open = '--keep-open' in argv[1:]
        config_path = rest[0] if rest else config.CONFIG_PATH

        def build() -> int:
            from . import arena_build
            config.ensure_runtime_assets()
            # The builder returns a result dictionary for Python callers.
            # Passing that dictionary to SystemExit reports a failed build.
            arena_build.main(config_path)
            return 0

        return _run_console(build, keep_open=keep_open)
    config.ensure_runtime_assets()
    if argv and argv[0] == '--cli':
        from . import cli
        if frozen:
            return _run_console(lambda: cli.main(argv[1:]))
        return cli.main(argv[1:])
    from . import arena_gui
    arena_gui.main(argv)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
