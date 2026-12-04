"""Regression for a real Mac M4 frozen-GUI failure in Beta 6.

pywebview's JavaScript API result threads are named _call. If WKWebView closes
before the callback returns, the native GUI loop is gone and the non-daemon
thread may survive forever, hanging a normal user exit or smoke validation.
Only that exact internal JS-return worker should be daemonized.
"""
from unittest.mock import patch
import threading
import types
import sys
import unittest

from audiobook_qc.desktop_web import _bound_mac_js_bridge_thread_lifecycle


class MacJSBridgeShutdownTests(unittest.TestCase):
    def test_only_js_return_threads_become_daemon_on_macos(self):
        util = types.ModuleType("webview.util")
        util.Thread = threading.Thread
        webview = types.ModuleType("webview")
        webview.util = util
        with (patch.dict(sys.modules, {"webview": webview, "webview.util": util}),
              patch("audiobook_qc.desktop_web.sys.platform", "darwin")):
            _bound_mac_js_bridge_thread_lifecycle()
            def _call():
                pass
            def generate_js_object():
                pass
            callback = util.Thread(target=_call)
            startup = util.Thread(target=generate_js_object)
            self.assertTrue(callback.daemon)
            self.assertFalse(startup.daemon)
            self.assertFalse(threading.Thread(target=_call).daemon)
            self.assertTrue(getattr(util.Thread, "_aqc_bridge_daemon_policy", False))
            cls = util.Thread
            _bound_mac_js_bridge_thread_lifecycle()
            self.assertIs(cls, util.Thread)

    def test_windows_only_js_result_threads_become_daemon(self):
        # The REAL Windows Qt/WebEngine smoke hung on Thread-4 (_call)
        # after closing. The same targeted policy is needed on win32.
        util = types.ModuleType("webview.util")
        util.Thread = threading.Thread
        webview = types.ModuleType("webview")
        webview.util = util
        with (patch.dict(sys.modules, {"webview": webview, "webview.util": util}),
              patch("audiobook_qc.desktop_web.sys.platform", "win32")):
            _bound_mac_js_bridge_thread_lifecycle()
            def _call():
                pass
            def generate_js_object():
                pass
            self.assertTrue(util.Thread(target=_call).daemon)
            self.assertFalse(util.Thread(target=generate_js_object).daemon)
            self.assertFalse(threading.Thread(target=_call).daemon)
            cls = util.Thread
            _bound_mac_js_bridge_thread_lifecycle()
            self.assertIs(cls, util.Thread)


if __name__ == "__main__":
    unittest.main()
