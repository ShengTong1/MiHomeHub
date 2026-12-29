# -*- coding: utf-8 -*-
"""开发期 GUI 自查工具：按 PID 抓任意窗口、按逻辑坐标点击/输入。

用法（先 cd 到项目根）：
  python tools/gui_probe.py list <pid>
  python tools/gui_probe.py grab <pid> <out.png> [window_index]
  python tools/gui_probe.py click <pid> <x> <y> [window_index]
所有坐标都是 Qt 逻辑坐标（客户端左上角为 0,0），内部按 DPI 换算成物理像素。
"""
import ctypes
import sys
import time
from ctypes import wintypes as w

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
user32.SetProcessDPIAware()


class RECT(ctypes.Structure):
    _fields_ = [("left", w.LONG), ("top", w.LONG), ("right", w.LONG), ("bottom", w.LONG)]


class POINT(ctypes.Structure):
    _fields_ = [("x", w.LONG), ("y", w.LONG)]


def windows_of(pid):
    found = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def cb(hwnd, _):
        p = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            r = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            found.append((hwnd, r.right - r.left, r.bottom - r.top, r.left, r.top))
        return True

    user32.EnumWindows(cb, 0)
    found.sort(key=lambda item: item[1] * item[2], reverse=True)
    return found


def dpi_scale():
    try:
        return user32.GetDpiForWindow(user32.GetForegroundWindow()) / 96.0
    except Exception:
        return 1.5


def grab(hwnd, wd, ht, path, scale):
    wd, ht = int(round(wd * scale)), int(round(ht * scale))
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, wd, ht)
    gdi32.SelectObject(mem, bmp)
    user32.PrintWindow(hwnd, mem, 2)

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
                    ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
                    ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG),
                    ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                    ("biClrImportant", w.DWORD)]

    bi = BIH()
    bi.biSize = ctypes.sizeof(bi)
    bi.biWidth = wd
    bi.biHeight = ht
    bi.biPlanes = 1
    bi.biBitCount = 32
    bi.biCompression = 0
    row = wd * 4
    buf = (ctypes.c_ubyte * (row * ht))()
    gdi32.GetDIBits(mem, bmp, 0, ht, buf, ctypes.byref(bi), 0)

    import struct
    header = b"BM" + struct.pack("<IHHI", 54 + len(buf), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, wd, ht, 1, 32, 0, len(buf), 2835, 2835, 0, 0)
    with open(path, "wb") as fh:
        fh.write(header + info + bytes(buf))
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    print(f"saved {path} ({wd}x{ht})")


def click(hwnd, x, y, scale):
    # 客户区坐标 -> 屏幕坐标
    pt = POINT(int(round(x)), int(round(y)))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    user32.SetCursorPos(pt.x, pt.y)
    time.sleep(0.05)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    print(f"clicked logical ({x},{y}) -> screen ({pt.x},{pt.y})")


def main():
    cmd = sys.argv[1]
    pid = int(sys.argv[2])
    wins = windows_of(pid)
    if not wins:
        print("no visible window for pid", pid)
        return 1
    if cmd == "list":
        for i, (hwnd, wd, ht, left, top) in enumerate(wins):
            print(i, hex(hwnd), f"{wd}x{ht}", f"at {left},{top}")
        return 0
    idx = int(sys.argv[4]) if len(sys.argv) > 4 and cmd == "grab" else 0
    hwnd, wd, ht, left, top = wins[idx] if idx < len(wins) else wins[0]
    if cmd == "grab":
        grab(hwnd, wd, ht, sys.argv[3], 1.5)
    elif cmd == "click":
        click(hwnd, float(sys.argv[3]), float(sys.argv[4]), 1.5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
