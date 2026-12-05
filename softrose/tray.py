"""Windows notification-area icon built with ctypes (no third-party packages)."""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x0001
NIF_ICON = 0x0002
NIF_TIP = 0x0004
NIF_INFO = 0x0010
NIIF_INFO = 0x0001
NIIF_NOSOUND = 0x0010
NIN_BALLOONUSERCLICK = 0x0405

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
SM_CYSMICON = 50
IDI_APPLICATION = 32512
HWND_MESSAGE = -3


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM)


class TrayIcon:
    """A tray icon with an Open/Exit menu, usable from a background thread."""

    def __init__(self, tooltip: str, icon: Optional[Path], open_label: str,
                 exit_label: str, on_open: Callable[[], None],
                 on_exit: Callable[[], None]) -> None:
        self.tooltip = tooltip[:120]
        self.icon = icon
        self.open_label = open_label
        self.exit_label = exit_label
        self.on_open = on_open
        self.on_exit = on_exit
        self._ready = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._nid: Optional[NOTIFYICONDATAW] = None
        self._icon_handle = None
        self._proc = None
        self._lock = threading.Lock()
        self._balloon_timer: Optional[threading.Timer] = None
        self._user32 = None
        self._shell32 = None
        self._kernel32 = None

    # ------------------------------------------------------------- public

    def start(self) -> bool:
        if os.name != "nt":
            return False
        with self._lock:
            if self._thread is not None:
                return bool(self._hwnd)
            self._thread = threading.Thread(target=self._run, name="softrose-tray", daemon=True)
            self._thread.start()
        self._ready.wait(4.0)
        return bool(self._hwnd)

    def stop(self) -> None:
        with self._lock:
            hwnd = self._hwnd
        if hwnd and self._user32 is not None:
            self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(2.5)

    def notify(self, title: str, text: str) -> None:
        timer = None
        with self._lock:
            nid = self._nid
            shell32 = self._shell32
            old = self._balloon_timer
            if old is not None:
                old.cancel()
            self._balloon_timer = None
            if nid is None or shell32 is None:
                return
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = (title or "SoftRose")[:63]
            nid.szInfo = (text or "")[:255]
            # Our own WAV is the notification sound, so the shell stays silent.
            nid.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            # Windows may keep a balloon up until it is clicked. Hide it
            # ourselves after a few seconds so it never stays on screen.
            timer = threading.Timer(5.0, self._clear_balloon)
            timer.daemon = True
            self._balloon_timer = timer
        timer.start()

    def _clear_balloon(self) -> None:
        with self._lock:
            nid = self._nid
            shell32 = self._shell32
            self._balloon_timer = None
            if nid is None or shell32 is None:
                return
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = ""
            nid.szInfo = ""
            nid.dwInfoFlags = 0
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP

    # ------------------------------------------------------------ internals

    def _load_libraries(self) -> bool:
        try:
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except OSError:
            return False
        u = self._user32
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.RegisterClassW.restype = wintypes.WORD
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                     wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                     wintypes.HANDLE, wintypes.HINSTANCE, wintypes.LPVOID]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                  wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        u.LoadIconW.restype = wintypes.HICON
        u.DestroyIcon.argtypes = [wintypes.HICON]
        u.DestroyIcon.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.CreatePopupMenu.restype = wintypes.HANDLE
        u.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL
        u.TrackPopupMenu.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                     ctypes.c_void_p]
        u.TrackPopupMenu.restype = wintypes.BOOL
        u.DestroyMenu.argtypes = [wintypes.HANDLE]
        u.DestroyMenu.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        self._shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD,
                                                    ctypes.POINTER(NOTIFYICONDATAW)]
        self._shell32.Shell_NotifyIconW.restype = wintypes.BOOL
        self._kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self._kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        return True

    def _run(self) -> None:
        try:
            if not self._load_libraries():
                self._ready.set()
                return
            self._create_window()
            self._ready.set()
            self._message_loop()
        except Exception:
            self._ready.set()
        finally:
            self._cleanup()

    def _create_window(self) -> None:
        u = self._user32
        hinst = self._kernel32.GetModuleHandleW(None)
        class_name = "SoftRoseTrayIcon"
        self._wndproc_ref = _WNDPROC(self._on_message)
        wc = WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(self._wndproc_ref, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        atom = u.RegisterClassW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:
            raise OSError("RegisterClassW failed")
        hwnd = u.CreateWindowExW(0, class_name, "SoftRose", 0, 0, 0, 0, 0,
                                 wintypes.HWND(HWND_MESSAGE), None, hinst, None)
        if not hwnd:
            raise OSError("CreateWindowExW failed")
        self._hwnd = hwnd
        icon = self._load_icon()
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = icon
        nid.szTip = self.tooltip
        if not self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            raise OSError("Shell_NotifyIconW failed")
        with self._lock:
            self._nid = nid
            self._icon_handle = icon

    def _load_icon(self):
        u = self._user32
        if self.icon is not None:
            try:
                if Path(self.icon).is_file():
                    handle = u.LoadImageW(None, str(self.icon), IMAGE_ICON,
                                          u.GetSystemMetrics(SM_CXSMICON),
                                          u.GetSystemMetrics(SM_CYSMICON), LR_LOADFROMFILE)
                    if handle:
                        return handle
            except Exception:
                pass
        return u.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

    def _message_loop(self) -> None:
        msg = wintypes.MSG()
        while self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

    def _on_message(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            event = int(lparam) & 0xFFFF
            if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK, NIN_BALLOONUSERCLICK):
                self._invoke(self.on_open)
                return 0
            if event == WM_RBUTTONUP:
                self._show_menu()
                return 0
        elif msg == WM_CLOSE:
            self._user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            self._user32.PostQuitMessage(0)
            return 0
        return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _show_menu(self) -> None:
        u = self._user32
        hwnd = self._hwnd
        menu = u.CreatePopupMenu()
        if not menu:
            return
        try:
            u.AppendMenuW(menu, MF_STRING, 1, self.open_label)
            u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            u.AppendMenuW(menu, MF_STRING, 2, self.exit_label)
            point = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(point))
            u.SetForegroundWindow(hwnd)
            command = u.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                                       point.x, point.y, 0, hwnd, None)
            u.PostMessageW(hwnd, 0, 0, 0)
        finally:
            u.DestroyMenu(menu)
        if command == 1:
            self._invoke(self.on_open)
        elif command == 2:
            self._invoke(self.on_exit)

    def _invoke(self, callback: Callable[[], None]) -> None:
        try:
            callback()
        except Exception:
            pass

    def _cleanup(self) -> None:
        with self._lock:
            nid = self._nid
            shell32 = self._shell32
            icon = self._icon_handle
            timer = self._balloon_timer
            self._balloon_timer = None
            self._nid = None
            self._hwnd = None
        if timer is not None:
            timer.cancel()
        if nid is not None and shell32 is not None:
            try:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
        if icon:
            try:
                self._user32.DestroyIcon(icon)
            except Exception:
                pass


def icon_candidates() -> list[Path]:
    base = getattr(__import__("sys"), "_MEIPASS", "")
    here = Path(__file__).resolve().parent.parent
    items: list[Path] = []
    if base:
        items.append(Path(base) / "softrose.ico")
    items.append(here / "softrose.ico")
    return items


def find_icon() -> Optional[Path]:
    for item in icon_candidates():
        if item.is_file():
            return item
    return None
