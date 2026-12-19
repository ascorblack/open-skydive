"""The Windows calls the app makes itself. Dexter owns input and capture."""

import ctypes
import os
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

WH_MOUSE_LL = 14
HC_ACTION = 0
PM_NOREMOVE = 0
WM_QUIT = 0x0012
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
KEY_DOWN = 0x8000
WDA_EXCLUDEFROMCAPTURE = 0x11
DPI_PER_MONITOR_V2 = -4
MONITOR_DEFAULTTONEAREST = 2
MDT_EFFECTIVE_DPI = 0
BASE_DPI = 96
DWMWA_EXTENDED_FRAME_BOUNDS = 9
EVENT_SYSTEM_FOREGROUND = 3
WINEVENT_OUTOFCONTEXT = 0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20
CLASS_NAME_CHARS = 256
SW_RESTORE = 9

LRESULT = wintypes.LPARAM


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class MONITORINFO(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    )


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(
    None,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.HWND,
    wintypes.LONG,
    wintypes.LONG,
    wintypes.DWORD,
    wintypes.DWORD,
)


def declare(function, restype, *argtypes) -> None:
    function.restype = restype
    function.argtypes = argtypes


declare(
    user32.SetWindowsHookExW,
    wintypes.HHOOK,
    ctypes.c_int,
    HOOKPROC,
    wintypes.HINSTANCE,
    wintypes.DWORD,
)
declare(
    user32.CallNextHookEx, LRESULT, wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
)
declare(user32.UnhookWindowsHookEx, wintypes.BOOL, wintypes.HHOOK)
declare(
    user32.GetMessageW,
    wintypes.BOOL,
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
)
declare(
    user32.PeekMessageW,
    wintypes.BOOL,
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
)
declare(
    user32.PostThreadMessageW,
    wintypes.BOOL,
    wintypes.DWORD,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
declare(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
declare(user32.GetDoubleClickTime, wintypes.UINT)
declare(user32.SetWindowDisplayAffinity, wintypes.BOOL, wintypes.HWND, wintypes.DWORD)
declare(user32.SetProcessDpiAwarenessContext, wintypes.BOOL, wintypes.HANDLE)
declare(user32.GetForegroundWindow, wintypes.HWND)
declare(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
declare(user32.BringWindowToTop, wintypes.BOOL, wintypes.HWND)
declare(user32.AttachThreadInput, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
declare(user32.IsWindow, wintypes.BOOL, wintypes.HWND)
declare(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
declare(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
declare(user32.GetClassNameW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
declare(
    user32.GetWindowThreadProcessId,
    wintypes.DWORD,
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
)
declare(user32.MonitorFromPoint, wintypes.HMONITOR, wintypes.POINT, wintypes.DWORD)
declare(user32.GetMonitorInfoW, wintypes.BOOL, wintypes.HMONITOR, ctypes.POINTER(MONITORINFO))
declare(
    user32.SetWinEventHook,
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HMODULE,
    WINEVENTPROC,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
)
declare(user32.UnhookWinEvent, wintypes.BOOL, wintypes.HANDLE)
declare(
    shcore.GetDpiForMonitor,
    ctypes.c_long,
    wintypes.HMONITOR,
    ctypes.c_int,
    ctypes.POINTER(wintypes.UINT),
    ctypes.POINTER(wintypes.UINT),
)
declare(
    dwmapi.DwmGetWindowAttribute,
    ctypes.c_long,
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
)
declare(kernel32.GetCurrentThreadId, wintypes.DWORD)
declare(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
declare(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
declare(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
declare(
    advapi32.OpenProcessToken,
    wintypes.BOOL,
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.HANDLE),
)
declare(
    advapi32.GetTokenInformation,
    wintypes.BOOL,
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
)
declare(shell32.SetCurrentProcessExplicitAppUserModelID, ctypes.c_long, wintypes.LPCWSTR)


def last_error(what: str) -> OSError:
    return ctypes.WinError(ctypes.get_last_error(), f"{what} failed")


def own_pid() -> int:
    return os.getpid()


def owner_pid(handle: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    return pid.value


def class_of(handle: int) -> str:
    name = ctypes.create_unicode_buffer(CLASS_NAME_CHARS)
    user32.GetClassNameW(handle, name, CLASS_NAME_CHARS)
    return name.value


def to_points(x: int, y: int) -> tuple[int, int]:
    """Screen points count from the monitor's physical corner, as in Qt and Dexter."""
    left, top, scale = monitor_at(x, y)
    return left + int((x - left) / scale), top + int((y - top) / scale)


def monitor_at(x: int, y: int) -> tuple[int, int, float]:
    """Left, top and scale of the monitor that shows the place."""
    monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    dpi, _ = wintypes.UINT(BASE_DPI), wintypes.UINT()
    user32.GetMonitorInfoW(monitor, ctypes.byref(info))
    shcore.GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, ctypes.byref(dpi), ctypes.byref(_))
    return info.rcMonitor.left, info.rcMonitor.top, dpi.value / BASE_DPI


def to_physical(x: int, y: int) -> tuple[int, int]:
    """The inverse of `to_points`."""
    left, top, scale = monitor_at(x, y)
    return left + round((x - left) * scale), top + round((y - top) * scale)


def window_bounds(handle: int) -> tuple[int, int, int, int] | None:
    """Left, top, right and bottom of the visible frame in screen points."""
    rect = wintypes.RECT()
    result = dwmapi.DwmGetWindowAttribute(
        handle, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)
    )
    if result != 0 or rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    return *to_points(rect.left, rect.top), *to_points(rect.right - 1, rect.bottom - 1)


def elevated(handle: int) -> bool:
    """Windows drops our input to a window of an elevated process without an error."""
    process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, owner_pid(handle))
    if not process:
        return True
    token = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(process, TOKEN_QUERY, ctypes.byref(token)):
            return True
        value, size = wintypes.DWORD(), wintypes.DWORD()
        read = advapi32.GetTokenInformation(
            token, TOKEN_ELEVATION, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(size)
        )
        return bool(read and value.value)
    finally:
        if token:
            kernel32.CloseHandle(token)
        kernel32.CloseHandle(process)
