"""Window capture backends.

Google Play Games renders inside a Hyper-V guest with hardware acceleration, so
there is no way to know in advance which capture method returns real pixels on
a given machine. Rather than guess, this module implements three and lets
`coc doctor` measure them:

  printwindow  PrintWindow + PW_RENDERFULLCONTENT. Works on many accelerated
               windows and does NOT need the window in front. Try first.
  wgc          Windows Graphics Capture (via the `windows-capture` package).
               The modern API, works with DirectX surfaces, window may be
               occluded. Needs Windows 10 1903+ and an extra dependency.
  bitblt       BitBlt from the screen DC. Always "works" but copies whatever is
               physically on screen, so the window must be visible and in
               front. Last resort.

Every backend returns BGR uint8 arrays (OpenCV's layout) of the client area.
"""

from __future__ import annotations

import ctypes
from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np

from .winapi import IS_WINDOWS, WindowInfo, _require_windows

if IS_WINDOWS:
    import win32con  # type: ignore
    import win32gui  # type: ignore
    import win32ui  # type: ignore


class CaptureError(RuntimeError):
    pass


@dataclass
class CaptureProbe:
    """What `coc doctor` learned about one backend."""

    name: str
    ok: bool
    detail: str
    width: int = 0
    height: int = 0
    mean_brightness: float = 0.0
    nonzero_ratio: float = 0.0
    unique_colors: int = 0
    seconds: float = 0.0

    @property
    def looks_blank(self) -> bool:
        """A frame that is technically captured but carries no image.

        The classic failure on accelerated windows is a fully black or fully
        uniform buffer. Few unique colours is the reliable tell: a real Clash of
        Clans frame has thousands.
        """
        return self.unique_colors < 50 or self.nonzero_ratio < 0.01


def crop_client(
    frame: np.ndarray, off_x: int, off_y: int, width: int, height: int
) -> np.ndarray:
    """Cut the client area out of a whole-window BGRA frame, as BGR.

    Clamped so that a window straddling a screen edge, or a stale rectangle
    read a moment before the window moved, yields a smaller image instead of
    raising -- the vision layer checks frame size anyway.
    """
    frame_h, frame_w = frame.shape[:2]
    x0 = max(0, min(off_x, frame_w))
    y0 = max(0, min(off_y, frame_h))
    x1 = max(x0, min(x0 + width, frame_w))
    y1 = max(y0, min(y0 + height, frame_h))
    return np.ascontiguousarray(frame[y0:y1, x0:x1, :3])  # BGRA -> BGR


class CaptureBackend(ABC):
    name: str = "base"

    @abstractmethod
    def grab(self, window: WindowInfo) -> np.ndarray:
        """Return the window's client area as a BGR array."""

    def close(self) -> None:
        """Release any retained OS resources."""


class PrintWindowBackend(CaptureBackend):
    """PrintWindow with PW_RENDERFULLCONTENT (flag 2).

    Flag 2 is undocumented but is what tells DWM to render accelerated content
    into the target DC. Without it this returns black for anything DirectX.

    Important: PrintWindow renders the *whole window*, title bar and borders
    included, starting at the window origin. Allocating a client-sized bitmap
    therefore captures the top-left corner of the window -- the image comes out
    shifted down by the title bar height with the bottom rows missing. So we
    allocate a window-sized bitmap and crop the client area out of it.
    """

    name = "printwindow"
    PW_RENDERFULLCONTENT = 0x00000002

    def grab(self, window: WindowInfo) -> np.ndarray:
        _require_windows()
        client_w, client_h = window.width, window.height
        if client_w <= 0 or client_h <= 0:
            raise CaptureError(f"window has no client area ({client_w}x{client_h})")

        # Fall back to the client size if the window rect was not populated,
        # which keeps older callers working rather than dividing by zero.
        win_w = window.win_width or client_w
        win_h = window.win_height or client_h
        off_x, off_y = window.client_offset

        window_dc = win32gui.GetWindowDC(window.hwnd)
        src_dc = win32ui.CreateDCFromHandle(window_dc)
        mem_dc = src_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(src_dc, win_w, win_h)
        mem_dc.SelectObject(bitmap)
        try:
            result = ctypes.windll.user32.PrintWindow(
                window.hwnd, mem_dc.GetSafeHdc(), self.PW_RENDERFULLCONTENT
            )
            if result != 1:
                raise CaptureError(f"PrintWindow returned {result}")
            raw = bitmap.GetBitmapBits(True)
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(win_h, win_w, 4)
            return crop_client(frame, off_x, off_y, client_w, client_h)
        finally:
            win32gui.DeleteObject(bitmap.GetHandle())
            mem_dc.DeleteDC()
            src_dc.DeleteDC()
            win32gui.ReleaseDC(window.hwnd, window_dc)


class BitBltBackend(CaptureBackend):
    """Copy the window's screen rectangle out of the desktop DC.

    Needs the window unobstructed and in front. Included because it is the one
    method that cannot fail for driver reasons -- if nothing else works, this
    will, at the cost of owning the screen.
    """

    name = "bitblt"

    def grab(self, window: WindowInfo) -> np.ndarray:
        _require_windows()
        width, height = window.width, window.height
        if width <= 0 or height <= 0:
            raise CaptureError(f"window has no client area ({width}x{height})")

        desktop_dc = win32gui.GetWindowDC(0)
        src_dc = win32ui.CreateDCFromHandle(desktop_dc)
        mem_dc = src_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(src_dc, width, height)
        mem_dc.SelectObject(bitmap)
        try:
            mem_dc.BitBlt(
                (0, 0), (width, height),
                src_dc, (window.left, window.top),
                win32con.SRCCOPY,
            )
            raw = bitmap.GetBitmapBits(True)
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 4)
            return np.ascontiguousarray(frame[:, :, :3])
        finally:
            win32gui.DeleteObject(bitmap.GetHandle())
            mem_dc.DeleteDC()
            src_dc.DeleteDC()
            win32gui.ReleaseDC(0, desktop_dc)


class WgcBackend(CaptureBackend):
    """Windows Graphics Capture via the `windows-capture` package.

    That library is callback-driven and owns a thread, so we start one session
    per window and keep the latest frame. Construction is deferred until the
    first grab() so that importing this module never costs a capture thread.
    """

    name = "wgc"

    def __init__(self) -> None:
        self._session = None
        self._control = None
        self._latest: np.ndarray | None = None
        self._hwnd: int | None = None

    def _ensure(self, window: WindowInfo) -> None:
        if self._session is not None and self._hwnd == window.hwnd:
            return
        self.close()

        try:
            from windows_capture import Frame, InternalCaptureControl, WindowsCapture
        except ImportError as exc:  # pragma: no cover
            raise CaptureError(
                "backend 'wgc' needs the optional dependency: "
                "pip install windows-capture"
            ) from exc

        capture = WindowsCapture(
            cursor_capture=False,
            draw_border=False,
            window_name=window.title or None,
        )

        @capture.event
        def on_frame_arrived(frame: "Frame", capture_control: "InternalCaptureControl"):
            # frame.frame_buffer is BGRA; keep a copy because the buffer is
            # recycled by the capture thread as soon as this returns.
            self._latest = np.ascontiguousarray(frame.frame_buffer[:, :, :3]).copy()

        @capture.event
        def on_closed():
            self._latest = None

        self._control = capture.start_free_threaded()
        self._session = capture
        self._hwnd = window.hwnd

    def grab(self, window: WindowInfo) -> np.ndarray:
        _require_windows()
        import time

        self._ensure(window)
        # Wait for the capture thread to deliver the first frame.
        deadline = time.monotonic() + 3.0
        while self._latest is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if self._latest is None:
            raise CaptureError("no frame arrived from Windows Graphics Capture in 3s")
        return self._latest

    def close(self) -> None:
        if self._control is not None:
            try:
                self._control.stop()
            except Exception:
                pass
        self._control = None
        self._session = None
        self._latest = None
        self._hwnd = None


BACKENDS: dict[str, type[CaptureBackend]] = {
    PrintWindowBackend.name: PrintWindowBackend,
    WgcBackend.name: WgcBackend,
    BitBltBackend.name: BitBltBackend,
}

# Order `coc doctor` tries them in: least intrusive first.
PROBE_ORDER = ("printwindow", "wgc", "bitblt")


def make_backend(name: str) -> CaptureBackend:
    try:
        return BACKENDS[name]()
    except KeyError:
        raise CaptureError(
            f"unknown capture backend {name!r}; choose from {', '.join(BACKENDS)}"
        ) from None


def probe(name: str, window: WindowInfo) -> CaptureProbe:
    """Grab one frame with `name` and report whether it carries a real image."""
    import time

    backend: CaptureBackend | None = None
    started = time.monotonic()
    try:
        backend = make_backend(name)
        frame = backend.grab(window)
        elapsed = time.monotonic() - started
        height, width = frame.shape[:2]
        # Count distinct colours on a subsample: exact counting on a 2M-pixel
        # frame is slow and we only need the order of magnitude.
        sample = frame.reshape(-1, 3)[::37]
        unique = len(np.unique(sample, axis=0))
        return CaptureProbe(
            name=name,
            ok=True,
            detail="captured",
            width=width,
            height=height,
            mean_brightness=float(frame.mean()),
            nonzero_ratio=float((frame.any(axis=2)).mean()),
            unique_colors=unique,
            seconds=elapsed,
        )
    except Exception as exc:
        return CaptureProbe(
            name=name,
            ok=False,
            detail=f"{type(exc).__name__}: {exc}",
            seconds=time.monotonic() - started,
        )
    finally:
        if backend is not None:
            backend.close()
