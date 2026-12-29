# -*- coding: utf-8 -*-
"""抓取指定进程里「宽 300-500、高 60-600」的可见窗口（桌面卡片），
用 PrintWindow 直接读窗口像素，不受遮挡影响。仅用于开发期自查。"""
import ctypes
import struct
import sys
from ctypes import wintypes as w

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32


class RECT(ctypes.Structure):
    _fields_ = [("left", w.LONG), ("top", w.LONG), ("right", w.LONG), ("bottom", w.LONG)]


def find_board(pid):
    result = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def cb(hwnd, _):
        p = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(hwnd):
            r = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            wd, ht = r.right - r.left, r.bottom - r.top
            if 300 < wd < 500 and 60 < ht < 700:
                result.append((hwnd, wd, ht))
        return True

    user32.EnumWindows(cb, 0)
    return result


def grab(hwnd, wd, ht, path):
    # 进程按 150% DPI 渲染时，PrintWindow 会把内容按 1.5 倍画进 DC，
    # 位图尺寸必须同步放大，否则只能拿到左上角一块。
    scale = sys.argv[3] if len(sys.argv) > 3 else "1"
    try:
        f = float(scale)
    except ValueError:
        f = 1.0
    wd, ht = int(round(wd * f)), int(round(ht * f))
    hdc = user32.GetWindowDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, wd, ht)
    gdi32.SelectObject(mem, bmp)
    ok = user32.PrintWindow(hwnd, mem, 2)

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
                    ("biPlanes", w.WORD), ("biBitCount", w.WORD), ("biCompression", w.DWORD),
                    ("biSizeImage", w.DWORD), ("biXPelsPerMeter", w.LONG),
                    ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD)]

    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(bi)
    bi.biWidth = wd
    bi.biHeight = ht           # 正数 = 自下而上，写 BMP 时保持同一约定
    bi.biPlanes = 1
    bi.biBitCount = 32
    bi.biCompression = 0
    buf = ctypes.create_string_buffer(wd * ht * 4)
    gdi32.GetDIBits(mem, bmp, 0, ht, buf, ctypes.byref(bi), 0)

    # 写 32 位 BMP
    row = wd * 4
    hdr = b"BM" + struct.pack("<IHHI", 14 + 40 + row * ht, 0, 0, 14 + 40)
    info = struct.pack("<IiiHHIIiiII", 40, wd, ht, 1, 32, 0, row * ht, 2835, 2835, 0, 0)
    with open(path, "wb") as f:
        f.write(hdr + info + buf.raw)

    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem)
    user32.ReleaseDC(hwnd, hdc)
    return bool(ok)


def main():
    pid = int(sys.argv[1])
    out = sys.argv[2]
    wins = find_board(pid)
    print("candidates:", [(h, a, b) for h, a, b in wins])
    if not wins:
        return 1
    hwnd, wd, ht = wins[-1]
    print("printwindow ok:", grab(hwnd, wd, ht, out), "size", wd, ht)
    return 0


if __name__ == "__main__":
    sys.exit(main())
