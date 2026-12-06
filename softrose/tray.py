"""Windows notification-area integration for LAN Messenger Pro.

The tray icon is implemented directly with the Windows API through ctypes, so
it does not require a third-party tray package.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Optional

from .config import APP_NAME, APP_SLUG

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

MENU_OPEN = 1001
MENU_EXIT = 1002

ERROR_CLASS_ALREADY_EXISTS = 1410

_CALLBACK_FACTORY = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)


class GUID(ctypes.Structure):
    """Windows GUID structure used by NOTIFYICONDATAW."""

    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    """Unicode Windows notification-area icon data."""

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
    """Unicode Windows window-class registration data."""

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


_WNDPROC = _CALLBACK_FACTORY(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)


class TrayIcon:
    """A Windows tray icon with Open, Exit and notification support."""

    def __init__(
        self,
        tooltip: str,
        icon: Optional[Path],
        open_label: str,
        exit_label: str,
        on_open: Callable[[], None],
        on_exit: Callable[[], None],
    ) -> None:
        self.tooltip = str(tooltip or APP_NAME)[:127]
        self.icon = Path(icon) if icon is not None else None
        self.open_label = str(open_label or ("Open " + APP_NAME))
        self.exit_label = str(exit_label or ("Exit " + APP_NAME))
        self.on_open = on_open
        self.on_exit = on_exit

        self.notice = ""

        self._ready = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hwnd: Optional[int] = None
        self._nid: Optional[NOTIFYICONDATAW] = None
        self._icon_handle = None
        self._owns_icon = False
        self._wndproc_ref = None

        self._lock = threading.RLock()
        self._balloon_timer: Optional[threading.Timer] = None

        self._user32 = None
        self._shell32 = None
        self._kernel32 = None

    # ------------------------------------------------------------- public API

    def start(self) -> bool:
        """Start the tray message loop in a background thread."""

        if os.name != "nt":
            return False

        with self._lock:
            if self._thread is not None:
                return bool(self._hwnd)

            self._thread = threading.Thread(
                target=self._run,
                name="lanmessengerpro-tray",
                daemon=True,
            )
            self._thread.start()

        self._ready.wait(4.0)
        return bool(self._hwnd)

    def stop(self) -> None:
        """Close the hidden tray window and stop its message loop."""

        with self._lock:
            hwnd = self._hwnd
            user32 = self._user32

        if hwnd and user32 is not None:
            try:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

        thread = self._thread
        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(2.5)

    def notify(self, title: str, text: str) -> None:
        """Display a temporary Windows notification balloon."""

        timer: Optional[threading.Timer] = None

        with self._lock:
            nid = self._nid
            shell32 = self._shell32

            old_timer = self._balloon_timer
            if old_timer is not None:
                old_timer.cancel()
            self._balloon_timer = None

            if nid is None or shell32 is None:
                return

            nid.uFlags = NIF_INFO
            nid.szInfoTitle = str(title or APP_NAME)[:63]
            nid.szInfo = str(text or "")[:255]

            # LAN Messenger Pro plays its selected WAV itself. Keeping the
            # shell notification silent prevents duplicate notification tones.
            nid.dwInfoFlags = NIIF_INFO | NIIF_NOSOUND

            shell32.Shell_NotifyIconW(
                NIM_MODIFY,
                ctypes.byref(nid),
            )

            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP

            timer = threading.Timer(5.0, self._clear_balloon)
            timer.daemon = True
            self._balloon_timer = timer

        if timer is not None:
            timer.start()

    # --------------------------------------------------------------- internals

    def _clear_balloon(self) -> None:
        """Remove a balloon that Windows has left visible."""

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

            try:
                shell32.Shell_NotifyIconW(
                    NIM_MODIFY,
                    ctypes.byref(nid),
                )
            except Exception:
                pass

            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP

    def _load_libraries(self) -> bool:
        """Load and configure the Windows API functions used by the tray."""

        try:
            self._user32 = ctypes.WinDLL(
                "user32",
                use_last_error=True,
            )
            self._shell32 = ctypes.WinDLL(
                "shell32",
                use_last_error=True,
            )
            self._kernel32 = ctypes.WinDLL(
                "kernel32",
                use_last_error=True,
            )
        except (AttributeError, OSError):
            return False

        user32 = self._user32
        shell32 = self._shell32
        kernel32 = self._kernel32

        user32.RegisterClassW.argtypes = [
            ctypes.POINTER(WNDCLASSW),
        ]
        user32.RegisterClassW.restype = wintypes.WORD

        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HANDLE,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND

        user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t

        user32.DestroyWindow.argtypes = [
            wintypes.HWND,
        ]
        user32.DestroyWindow.restype = wintypes.BOOL

        user32.PostMessageW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostMessageW.restype = wintypes.BOOL

        user32.PostQuitMessage.argtypes = [
            ctypes.c_int,
        ]

        user32.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.restype = ctypes.c_int

        user32.TranslateMessage.argtypes = [
            ctypes.POINTER(wintypes.MSG),
        ]
        user32.TranslateMessage.restype = wintypes.BOOL

        user32.DispatchMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
        ]
        user32.DispatchMessageW.restype = ctypes.c_ssize_t

        user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.LoadImageW.restype = wintypes.HANDLE

        user32.LoadIconW.argtypes = [
            wintypes.HINSTANCE,
            ctypes.c_void_p,
        ]
        user32.LoadIconW.restype = wintypes.HICON

        user32.DestroyIcon.argtypes = [
            wintypes.HICON,
        ]
        user32.DestroyIcon.restype = wintypes.BOOL

        user32.GetSystemMetrics.argtypes = [
            ctypes.c_int,
        ]
        user32.GetSystemMetrics.restype = ctypes.c_int

        user32.CreatePopupMenu.argtypes = []
        user32.CreatePopupMenu.restype = wintypes.HANDLE

        user32.AppendMenuW.argtypes = [
            wintypes.HANDLE,
            wintypes.UINT,
            ctypes.c_size_t,
            wintypes.LPCWSTR,
        ]
        user32.AppendMenuW.restype = wintypes.BOOL

        user32.TrackPopupMenu.argtypes = [
            wintypes.HANDLE,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            ctypes.c_void_p,
        ]

        # TPM_RETURNCMD returns the selected numeric command. Declaring this as
        # BOOL would collapse every non-zero command to 1.
        user32.TrackPopupMenu.restype = wintypes.UINT

        user32.DestroyMenu.argtypes = [
            wintypes.HANDLE,
        ]
        user32.DestroyMenu.restype = wintypes.BOOL

        user32.GetCursorPos.argtypes = [
            ctypes.POINTER(wintypes.POINT),
        ]
        user32.GetCursorPos.restype = wintypes.BOOL

        user32.SetForegroundWindow.argtypes = [
            wintypes.HWND,
        ]
        user32.SetForegroundWindow.restype = wintypes.BOOL

        shell32.Shell_NotifyIconW.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(NOTIFYICONDATAW),
        ]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        kernel32.GetModuleHandleW.argtypes = [
            wintypes.LPCWSTR,
        ]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

        return True

    def _run(self) -> None:
        """Create the tray icon and run its Windows message loop."""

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
        """Create the hidden message-only window used by the tray icon."""

        user32 = self._user32
        kernel32 = self._kernel32
        shell32 = self._shell32

        if user32 is None or kernel32 is None or shell32 is None:
            raise OSError("Windows tray libraries are unavailable")

        instance = kernel32.GetModuleHandleW(None)
        class_name = APP_SLUG + "TrayIcon"

        self._wndproc_ref = _WNDPROC(self._on_message)

        window_class = WNDCLASSW()
        window_class.lpfnWndProc = ctypes.cast(
            self._wndproc_ref,
            ctypes.c_void_p,
        )
        window_class.hInstance = instance
        window_class.lpszClassName = class_name

        atom = user32.RegisterClassW(
            ctypes.byref(window_class),
        )
        if (
            not atom
            and ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS
        ):
            raise OSError("RegisterClassW failed")

        hwnd = user32.CreateWindowExW(
            0,
            class_name,
            APP_NAME,
            0,
            0,
            0,
            0,
            0,
            wintypes.HWND(HWND_MESSAGE),
            None,
            instance,
            None,
        )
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

        if not shell32.Shell_NotifyIconW(
            NIM_ADD,
            ctypes.byref(nid),
        ):
            raise OSError("Shell_NotifyIconW failed")

        with self._lock:
            self._nid = nid
            self._icon_handle = icon

    def _load_icon(self):
        """Load the configured application icon or the Windows default icon."""

        user32 = self._user32
        if user32 is None:
            return None

        icon = self.icon
        if icon is not None:
            try:
                if icon.is_file():
                    handle = user32.LoadImageW(
                        None,
                        str(icon),
                        IMAGE_ICON,
                        user32.GetSystemMetrics(SM_CXSMICON),
                        user32.GetSystemMetrics(SM_CYSMICON),
                        LR_LOADFROMFILE,
                    )
                    if handle:
                        self._owns_icon = True
                        return handle
            except Exception:
                pass

        self._owns_icon = False
        return user32.LoadIconW(
            None,
            ctypes.c_void_p(IDI_APPLICATION),
        )

    def _message_loop(self) -> None:
        """Process events sent to the hidden tray window."""

        user32 = self._user32
        if user32 is None:
            return

        message = wintypes.MSG()

        while True:
            result = user32.GetMessageW(
                ctypes.byref(message),
                None,
                0,
                0,
            )
            if result <= 0:
                break

            user32.TranslateMessage(
                ctypes.byref(message),
            )
            user32.DispatchMessageW(
                ctypes.byref(message),
            )

    def _on_message(self, hwnd, message, wparam, lparam):
        """Handle tray mouse events and hidden-window lifecycle events."""

        if message == WM_TRAY:
            event = int(lparam) & 0xFFFF

            if event in (
                WM_LBUTTONUP,
                WM_LBUTTONDBLCLK,
                NIN_BALLOONUSERCLICK,
            ):
                self._invoke(self.on_open)
                return 0

            if event == WM_RBUTTONUP:
                self._show_menu()
                return 0

        elif message == WM_CLOSE:
            if self._user32 is not None:
                self._user32.DestroyWindow(hwnd)
            return 0

        elif message == WM_DESTROY:
            if self._user32 is not None:
                self._user32.PostQuitMessage(0)
            return 0

        if self._user32 is not None:
            return self._user32.DefWindowProcW(
                hwnd,
                message,
                wparam,
                lparam,
            )

        return 0

    def _show_menu(self) -> None:
        """Show the Open/Exit context menu beside the tray icon."""

        user32 = self._user32
        hwnd = self._hwnd

        if user32 is None or not hwnd:
            return

        menu = user32.CreatePopupMenu()
        if not menu:
            return

        try:
            user32.AppendMenuW(
                menu,
                MF_STRING,
                MENU_OPEN,
                self.open_label,
            )
            user32.AppendMenuW(
                menu,
                MF_SEPARATOR,
                0,
                None,
            )
            user32.AppendMenuW(
                menu,
                MF_STRING,
                MENU_EXIT,
                self.exit_label,
            )

            point = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                return

            # Required by Windows so the menu closes correctly when the user
            # clicks elsewhere.
            user32.SetForegroundWindow(hwnd)

            command = user32.TrackPopupMenu(
                menu,
                TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                point.x,
                point.y,
                0,
                hwnd,
                None,
            )

            if command == MENU_OPEN:
                self._invoke(self.on_open)
            elif command == MENU_EXIT:
                self._invoke(self.on_exit)
        finally:
            user32.DestroyMenu(menu)

    @staticmethod
    def _invoke(callback: Callable[[], None]) -> None:
        """Run a user callback without blocking the Windows message loop."""

        def runner() -> None:
            try:
                callback()
            except Exception:
                pass

        threading.Thread(
            target=runner,
            name="lanmessengerpro-tray-action",
            daemon=True,
        ).start()

    def _cleanup(self) -> None:
        """Remove the icon and release all Windows resources."""

        with self._lock:
            timer = self._balloon_timer
            self._balloon_timer = None

            nid = self._nid
            self._nid = None

            icon = self._icon_handle
            self._icon_handle = None

            owns_icon = self._owns_icon
            self._owns_icon = False

            shell32 = self._shell32
            user32 = self._user32

            self._hwnd = None

        if timer is not None:
            timer.cancel()

        if nid is not None and shell32 is not None:
            try:
                shell32.Shell_NotifyIconW(
                    NIM_DELETE,
                    ctypes.byref(nid),
                )
            except Exception:
                pass

        if icon and owns_icon and user32 is not None:
            try:
                user32.DestroyIcon(icon)
            except Exception:
                pass


def find_icon() -> Optional[Path]:
    """Locate the application icon in source and frozen installations."""

    candidates = []

    frozen_base = getattr(sys, "_MEIPASS", "")
    if frozen_base:
        base = Path(frozen_base)
        candidates.extend(
            [
                base / "lanmessenger.ico",
                base / "LANMessengerPro.ico",
                base / "lanmessenger" / "lanmessenger.ico",
                base / "lanmessenger" / "LANMessengerPro.ico",
                # Transitional fallback until old build assets are renamed.
                base / "softrose.ico",
                base / "softrose" / "softrose.ico",
            ]
        )

    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve()
        candidates.extend(
            [
                executable.with_suffix(".ico"),
                executable.parent / "lanmessenger.ico",
                executable.parent / "LANMessengerPro.ico",
                # Transitional fallback for an older portable bundle.
                executable.parent / "softrose.ico",
            ]
        )

    package_dir = Path(__file__).resolve().parent
    project_dir = package_dir.parent

    candidates.extend(
        [
            package_dir / "lanmessenger.ico",
            package_dir / "LANMessengerPro.ico",
            project_dir / "lanmessenger.ico",
            project_dir / "LANMessengerPro.ico",
            # Transitional fallback while the repository asset keeps its
            # previous filename.
            package_dir / "softrose.ico",
            project_dir / "softrose.ico",
        ]
    )

    seen = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate

        key = str(resolved).casefold()
        if key in seen:
            continue
        seen.add(key)

        if candidate.is_file():
            return candidate

    return None
