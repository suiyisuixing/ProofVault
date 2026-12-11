"""Win32 handles used by the local runtime. Imported only on native Windows."""

import ctypes
import errno
import msvcrt
import os
from ctypes import wintypes
from pathlib import Path

from ctypes import WinDLL

kernel = WinDLL("kernel32", use_last_error=True)
INVALID_HANDLE = ctypes.c_void_p(-1).value
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_ATTRIBUTE_NORMAL = 0x80
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
SHARE_READ_WRITE_DELETE = 0x07
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
CREATE_NEW = 1
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
SYNCHRONIZE = 0x00100000
ERROR_INVALID_PARAMETER = 87


class AttributeTag(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]


kernel.GetFileInformationByHandleEx.argtypes = (
    wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(AttributeTag), wintypes.DWORD,
)
kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
kernel.CreateFileW.argtypes = (
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
)
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel.CloseHandle.restype = wintypes.BOOL
kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
kernel.WaitForSingleObject.restype = wintypes.DWORD


def open_no_follow(path: Path, flags: int) -> int:
    """Open the final entry itself and refuse reparse points before any I/O."""
    access = flags & (os.O_WRONLY | os.O_RDWR)
    desired = GENERIC_WRITE if access == os.O_WRONLY else GENERIC_READ
    if access == os.O_RDWR:
        desired |= GENERIC_WRITE
    disposition = OPEN_EXISTING
    if flags & os.O_CREAT:
        disposition = CREATE_NEW if flags & os.O_EXCL else OPEN_ALWAYS
    handle = kernel.CreateFileW(
        os.fspath(path), desired, SHARE_READ_WRITE_DELETE, None, disposition,
        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, None,
    )
    if handle == INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = AttributeTag()
        if not kernel.GetFileInformationByHandleEx(handle, FILE_ATTRIBUTE_TAG_INFO_CLASS,
                                                   ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(errno.ELOOP, "Refusing a Windows reparse point", path)
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_NOINHERIT | access)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return fd


class ProcessHandle:
    def __init__(self, pid: int):
        self.handle = kernel.OpenProcess(SYNCHRONIZE, False, pid)
        if not self.handle:
            error = ctypes.get_last_error()
            if error == ERROR_INVALID_PARAMETER:
                raise ProcessLookupError(pid)
            raise ctypes.WinError(error)

    def alive(self) -> bool:
        result = kernel.WaitForSingleObject(self.handle, 0)
        if result == WAIT_OBJECT_0:
            return False
        if result != WAIT_TIMEOUT:
            raise ctypes.WinError(ctypes.get_last_error())
        return True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        kernel.CloseHandle(self.handle)
