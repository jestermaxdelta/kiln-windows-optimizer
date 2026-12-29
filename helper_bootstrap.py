"""Start the packaged administrator process before application and runtime imports."""

import os
import sys

_environment = None


def child_environment():
    return (_environment if _environment is not None else os.environ).copy()


def clean_environment(system, scratch, program_files):
    root = os.path.dirname(system)
    return {
        "SystemRoot": root,
        "windir": root,
        "SystemDrive": os.path.splitdrive(root)[0],
        "PATH": system,
        "ComSpec": os.path.join(system, "cmd.exe"),
        "ProgramFiles": program_files,
        "ProgramW6432": program_files,
        "PSModulePath": os.path.join(system, r"WindowsPowerShell\v1.0\Modules"),
        "TEMP": scratch,
        "TMP": scratch,
        "USERPROFILE": scratch,
        "LOCALAPPDATA": scratch,
        "APPDATA": scratch,
    }


def private_directory(c, kernel, path):
    class Attributes(c.Structure):
        _fields_ = [("size", c.c_uint32), ("descriptor", c.c_void_p), ("inherit", c.c_int)]

    adv = c.WinDLL("advapi32", winmode=0x800, use_last_error=True)
    descriptor = c.c_void_p()
    # Protected DACL, inherited only by SYSTEM and Administrators. Never reuse a directory.
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", 1, c.byref(descriptor), None
    ):
        raise c.WinError(c.get_last_error())
    try:
        attrs = Attributes(c.sizeof(Attributes), descriptor, 0)
        if not kernel.CreateDirectoryW(path, c.byref(attrs)):
            raise c.WinError(c.get_last_error())
    finally:
        kernel.LocalFree(descriptor)


def prepare():
    global _environment
    if _environment is not None:
        return
    if not getattr(sys, "frozen", False) or len(sys.argv) != 4:
        raise PermissionError("Packaged helper required.")
    os.environ.clear()
    import ctypes as c

    kernel = c.WinDLL("kernel32", use_last_error=True)
    buf = c.create_unicode_buffer(32768)
    if not 0 < kernel.GetSystemDirectoryW(buf, len(buf)) < len(buf):
        raise OSError("Cannot locate System32.")
    system = buf.value
    os.chdir(system)
    if not kernel.SetDllDirectoryW(None):
        raise c.WinError(c.get_last_error())
    root = os.path.dirname(system)
    os.environ["SystemRoot"] = root
    shell = c.WinDLL("shell32", winmode=0x800)
    if not shell.IsUserAnAdmin() or shell.SHGetFolderPathW(None, 0x26, None, 0, buf):
        raise PermissionError("Administrator and Program Files required.")
    scratch = os.path.join(root, "Temp", "Kiln-" + os.urandom(16).hex())
    private_directory(c, kernel, scratch)
    import atexit

    def release():
        try:
            os.rmdir(scratch)
        except OSError:
            pass  # Never follow or recursively delete leftovers from a servicing operation.

    atexit.register(release)
    _environment = clean_environment(system, scratch, buf.value)
    os.environ.update(_environment)


def main():
    try:
        prepare()
        import elevation

        return elevation.helper(*sys.argv[2:])
    except Exception:
        # This is a windowless process. The parent handles disconnects and recovery.
        return 2
