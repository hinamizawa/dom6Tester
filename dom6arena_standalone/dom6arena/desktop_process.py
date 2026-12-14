"""Start desktop workers and keep Windows engine processes in their job."""
import os
import subprocess
import sys


def command(action, *args):
    return [sys.executable, "-B", "-X", "utf8", "-m", "dom6arena.desktop_backend", action, *map(str, args)]


if os.name == "nt":
    import ctypes
    from ctypes import wintypes as win

    class BasicLimitInformation(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", win.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", win.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", win.DWORD), ("SchedulingClass", win.DWORD),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation), ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (win.LPVOID, win.LPCWSTR)
    kernel.CreateJobObjectW.restype = win.HANDLE
    kernel.SetInformationJobObject.argtypes = (win.HANDLE, ctypes.c_int, win.LPVOID, win.DWORD)
    kernel.SetInformationJobObject.restype = win.BOOL
    kernel.OpenProcess.argtypes = (win.DWORD, win.BOOL, win.DWORD)
    kernel.OpenProcess.restype = win.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (win.HANDLE, win.HANDLE)
    kernel.AssignProcessToJobObject.restype = win.BOOL
    kernel.CloseHandle.argtypes = (win.HANDLE,)
    kernel.CloseHandle.restype = win.BOOL

    class WindowsJob:
        def __init__(self):
            self.handle = kernel.CreateJobObjectW(None, None)
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = ExtendedLimitInformation()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                error = ctypes.WinError(ctypes.get_last_error())
                self.close()
                raise error

        def add(self, pid):
            handle = kernel.OpenProcess(0x0100 | 0x0001, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not kernel.AssignProcessToJobObject(self.handle, handle):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                kernel.CloseHandle(handle)

        def close(self):
            if self.handle:
                kernel.CloseHandle(self.handle)
                self.handle = None


def start_backend(action, *args, new_session=False, **options):
    argv = command(action, *args)
    if os.name != "nt":
        return subprocess.Popen(argv, start_new_session=new_session, **options), None

    job = WindowsJob()
    try:
        process = subprocess.Popen([*argv, "--wait-for-parent"], stdin=subprocess.PIPE,
                                   creationflags=subprocess.CREATE_NO_WINDOW, **options)
        try:
            # Release the worker only after descendants can inherit its job.
            with process.stdin as ready:
                job.add(process.pid)
                ready.write(b"1")
        except BaseException:
            process.kill()
            process.wait()
            if process.stdout is not None:
                process.stdout.close()
            raise
    except BaseException:
        job.close()
        raise
    return process, job
