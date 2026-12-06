"""Check startup, graceful termination and cleanup before the HTTP loop is ready."""
import os
import runpy
import signal
import sys
import threading
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gateway import config, server


class GatewayStartup(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.settings = config.load({"HOST": "127.0.0.1", "PORT": "0", "DATA_DIR": root,
                                     "ENVIRONMENTS_FILE": "gateway/environments_test.json",
                                     "WORKER_BACKEND": "subprocess", "ADMIN_TOKEN_FILE": os.devnull,
                                     "SUPABASE_SERVICE_KEY_FILE": os.devnull})
        self.gateway = server.Gateway(self.settings)
        self.addCleanup(self.gateway.close)
        self.start_pool = self.enterContext(patch.object(self.gateway.pool, "start"))
        self.close = self.enterContext(patch.object(self.gateway, "close", wraps=self.gateway.close))
        self.enterContext(patch.object(server, "Gateway", return_value=self.gateway))
        self.enterContext(patch.object(server.Handler, "gateway", create=True))
        self.http_class = self.enterContext(patch.object(server, "ThreadingHTTPServer"))
        self.http = self.http_class.return_value
        self.http.server_address = ("127.0.0.1", 8000)
        self.signals = {}
        self.enterContext(patch.object(signal, "signal", side_effect=self.signals.__setitem__))

    def test_signal_stops_the_http_loop_before_closing_the_gateway(self):
        order = []
        self.http.shutdown.side_effect = lambda: order.append("shutdown")
        self.http.server_close.side_effect = lambda: order.append("close HTTP")
        def start():
            self.assertEqual(set(self.signals), {signal.SIGTERM, signal.SIGINT})
            self.start_pool.assert_called_once_with()
            self.signals[signal.SIGTERM](signal.SIGTERM, None)
        with patch.object(server, "threading") as threads:
            stop = threading.Event()
            threads.Event.return_value = stop
            threads.Thread.return_value.start.side_effect = start
            with patch.object(stop, "wait", side_effect=lambda: self.assertTrue(stop.is_set())):
                server.serve(self.settings)
        self.http_class.assert_called_once_with(("127.0.0.1", 0), server.Handler)
        threads.Thread.assert_called_once_with(target=self.http.serve_forever, name="http", daemon=True)
        self.assertTrue(stop.is_set())
        self.assertEqual(order, ["shutdown", "close HTTP"])
        self.close.assert_called_once_with()

    def test_pool_start_failure_releases_the_port_and_database(self):
        self.start_pool.side_effect = OSError("worker startup failed")
        with self.assertRaisesRegex(OSError, "worker startup failed"):
            server.serve(self.settings)
        self.http.shutdown.assert_not_called()
        self.http.server_close.assert_called_once_with()
        self.close.assert_called_once_with()

    def test_bind_failure_closes_the_gateway_before_returning_the_error(self):
        self.http_class.side_effect = OSError("port occupied")
        with self.assertRaisesRegex(OSError, "port occupied"):
            server.serve(self.settings)
        self.start_pool.assert_not_called()
        self.close.assert_called_once_with()

    def test_cli_uses_loaded_settings_and_reports_an_invalid_configuration(self):
        with patch.object(config, "load", return_value=self.settings), patch.object(server, "serve") as serve, \
                patch.object(server.logging, "basicConfig") as logging:
            server.main()
        self.assertEqual(logging.call_args.kwargs["level"], self.settings.log_level)
        serve.assert_called_once_with(self.settings)
        with patch.dict(sys.modules), patch.object(config, "load", side_effect=ValueError("invalid environment")), \
                self.assertRaisesRegex(SystemExit, "bad configuration: invalid environment"):
            sys.modules.pop("gateway.server")
            runpy.run_module("gateway.server", run_name="__main__")
