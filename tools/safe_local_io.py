"""Fail-closed local file access for workspace-owned harness state.

Path checks alone are vulnerable to a file being swapped for a symlink between
validation and open.  This module validates the opened handle's final path
before exposing bytes or writing data.  Windows uses CreateFileW with
FILE_FLAG_OPEN_REPARSE_POINT; POSIX uses O_NOFOLLOW plus /proc fd validation.
"""
from __future__ import annotations

import ctypes
import os
import stat
from pathlib import Path


class UnsafeLocalPathError(OSError):
    """The requested path or opened handle was not a regular local file."""


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(str(path)))


def _inside(path: Path, root: Path) -> bool:
    try:
        path_value = os.path.normcase(str(_absolute(path)))
        root_value = os.path.normcase(str(_absolute(root)))
        return os.path.commonpath((path_value, root_value)) == root_value
    except (ValueError, OSError):
        return False


def ensure_safe_directory(root: Path, directory: Path, *, create: bool = False) -> Path:
    """Return a non-reparse directory within root, creating it when allowed."""
    root = _absolute(root)
    directory = _absolute(directory)
    if not _inside(directory, root):
        raise UnsafeLocalPathError("directory outside workspace")
    try:
        root_info = os.lstat(root)
    except OSError as exc:
        raise UnsafeLocalPathError("unsafe workspace root") from exc
    if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode):
        raise UnsafeLocalPathError("unsafe workspace root")
    relative = directory.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if not current.exists():
            if not create:
                raise FileNotFoundError(current)
            current.mkdir()
        info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            raise UnsafeLocalPathError("unsafe managed directory")
    return directory


def _kernel32():
    """Configure the Win32 calls once so 64-bit handles are never truncated."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    )
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetFileInformationByHandle.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
    kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel32.GetFinalPathNameByHandleW.argtypes = (
        wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
    )
    kernel32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
    return kernel32


def _windows_handle(path: Path, *, write: bool, create: bool) -> int:
    kernel32 = _kernel32()
    generic_read, generic_write = 0x80000000, 0x40000000
    share = 0x1 | 0x2 | 0x4
    open_existing, open_always = 3, 4
    file_attribute_normal, open_reparse = 0x80, 0x00200000
    access = generic_write if write else generic_read
    handle = kernel32.CreateFileW(
        str(path), access, share, None, open_always if create else open_existing,
        file_attribute_normal | open_reparse, None,
    )
    invalid = ctypes.c_void_p(-1).value
    if handle == invalid:
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    return handle


def _windows_final_path(handle: int) -> Path:
    kernel32 = _kernel32()
    size = kernel32.GetFinalPathNameByHandleW(handle, None, 0, 0)
    if not size:
        raise OSError(ctypes.get_last_error(), "GetFinalPathNameByHandleW failed")
    buffer = ctypes.create_unicode_buffer(size + 1)
    if not kernel32.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0):
        raise OSError(ctypes.get_last_error(), "GetFinalPathNameByHandleW failed")
    value = buffer.value
    if value.startswith("\\\\?\\UNC\\"):
        value = "\\\\" + value[8:]
    elif value.startswith("\\\\?\\"):
        value = value[4:]
    return Path(value)


def _windows_reparse(handle: int) -> bool:
    class Info(ctypes.Structure):
        _fields_ = [
            ("attributes", ctypes.c_uint32), ("creation_low", ctypes.c_uint32), ("creation_high", ctypes.c_uint32),
            ("access_low", ctypes.c_uint32), ("access_high", ctypes.c_uint32), ("write_low", ctypes.c_uint32),
            ("write_high", ctypes.c_uint32), ("volume", ctypes.c_uint32), ("size_high", ctypes.c_uint32),
            ("size_low", ctypes.c_uint32), ("links", ctypes.c_uint32), ("index_high", ctypes.c_uint32), ("index_low", ctypes.c_uint32),
        ]
    info = Info()
    if not _kernel32().GetFileInformationByHandle(handle, ctypes.byref(info)):
        raise OSError(ctypes.get_last_error(), "GetFileInformationByHandle failed")
    return bool(info.attributes & 0x400)


def _open_checked(path: Path, root: Path, *, write: bool, create: bool):
    path = _absolute(path)
    root = _absolute(root)
    ensure_safe_directory(root, path.parent, create=create)
    if not _inside(path, root):
        raise UnsafeLocalPathError("file outside workspace")
    if os.name == "nt":
        handle = _windows_handle(path, write=write, create=create)
        fd = -1
        try:
            if _windows_reparse(handle) or not _inside(_windows_final_path(handle), root):
                raise UnsafeLocalPathError("opened reparse or external file")
            import msvcrt
            flags = os.O_BINARY | (os.O_WRONLY if write else os.O_RDONLY)
            if write:
                flags |= os.O_APPEND
            fd = msvcrt.open_osfhandle(handle, flags)
            handle = None  # CRT fd owns the Win32 handle after this point.
            stream = os.fdopen(fd, "ab" if write else "rb")
            fd = -1
            return stream
        except Exception:
            if fd >= 0:
                os.close(fd)
            elif handle is not None:
                _kernel32().CloseHandle(handle)
            raise
    flags = os.O_WRONLY if write else os.O_RDONLY
    if write:
        flags |= os.O_APPEND | (os.O_CREAT if create else 0)
    if not hasattr(os, "O_NOFOLLOW"):
        raise UnsafeLocalPathError("safe local I/O requires O_NOFOLLOW on this platform")
    flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise UnsafeLocalPathError("opened non-regular file")
        proc_link = Path(f"/proc/self/fd/{fd}")
        if not proc_link.exists():
            raise UnsafeLocalPathError("safe local I/O requires fd path validation")
        final = Path(os.readlink(proc_link))
        if not _inside(final, root):
            raise UnsafeLocalPathError("opened external file")
        return os.fdopen(fd, "ab" if write else "rb")
    except Exception:
        os.close(fd)
        raise


def safe_read_text(path: Path, root: Path, *, max_bytes: int | None = None) -> str:
    return safe_read_bytes(path, root, max_bytes=max_bytes).decode("utf-8", errors="replace")


def safe_read_bytes(path: Path, root: Path, *, max_bytes: int | None = None) -> bytes:
    """Read a regular file only after validating the opened handle."""
    with _open_checked(path, root, write=False, create=False) as handle:
        return handle.read(max_bytes) if max_bytes is not None else handle.read()


def safe_append_text(path: Path, root: Path, text: str) -> None:
    with _open_checked(path, root, write=True, create=True) as handle:
        handle.write(text.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
