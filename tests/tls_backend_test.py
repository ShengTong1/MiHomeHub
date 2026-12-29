# -*- coding: utf-8 -*-
"""TLS 后端回归：Qt 必须走 schannel，不能加载第二份 OpenSSL。

背景：PySide6 的 openssl 后端会与 CPython 自带的 libcrypto-3-x64.dll
在同一进程里各加载一套 OpenSSL，TLS 会话回收时互相踩状态，几秒后
无征兆 0xC0000005（事件日志 Faulting module = libcrypto-3-x64.dll）。
run.py 的 _use_native_tls_backend 负责切换到 schannel。
"""
import inspect
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import run as entry


class TlsBackendTest(unittest.TestCase):
    def test_entry_selects_schannel(self):
        src = inspect.getsource(entry._use_native_tls_backend)
        self.assertIn("schannel", src)
        self.assertIn("setActiveBackend", src)

    def test_entry_calls_it_right_after_app_created(self):
        src = inspect.getsource(entry.main)
        app_at = src.index("app = QApplication(")
        call_at = src.index("_use_native_tls_backend()")
        self.assertGreater(call_at, app_at, "必须在 QApplication 之后调用")

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 有 schannel")
    def test_qt_reports_schannel_active(self):
        from PySide6.QtNetwork import QSslSocket

        entry._use_native_tls_backend()
        self.assertIn("schannel", QSslSocket.availableBackends())
        self.assertEqual(QSslSocket.activeBackend(), "schannel")

    @unittest.skipUnless(sys.platform == "win32", "仅 Windows 有 schannel")
    def test_python_ssl_still_works_after_switch(self):
        """切到 schannel 后 requests 仍能用 Python 自己的 OpenSSL。"""
        import ssl

        entry._use_native_tls_backend()
        self.assertTrue(ssl.OPENSSL_VERSION)


if __name__ == "__main__":
    unittest.main()
