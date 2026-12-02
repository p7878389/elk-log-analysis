"""Exercise the deployment check as a CLI against two separate HTTP origins."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from threading import Thread
import unittest


CHECK = Path(__file__).resolve().parents[1] / "deploy" / "check-admin-ui.py"
PAGE = '<script type="module" src="app.js"></script><link rel="stylesheet" href="app.css">'


@contextmanager
def site(routes, requests):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            route = routes.get(self.path)
            if route is None:
                self.send_error(404)
                return
            status, headers, body = route
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class RedirectTests(unittest.TestCase):
    def test_same_origin_redirects_and_relative_assets(self):
        routes = {
            "/admin/": (302, {"Location": "/console/"}, ""),
            "/console/": (200, {"Content-Type": "text/html"}, PAGE),
            "/console/app.js": (307, {"Location": "bundle.js"}, ""),
            "/console/bundle.js": (200, {"Content-Type": "text/javascript"}, "export {};"),
            "/console/app.css": (200, {"Content-Type": "text/css"}, "body{}"),
        }
        with site(routes, []) as origin:
            result = subprocess.run([sys.executable, CHECK, origin], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_cross_origin_redirect_rejected_before_request(self):
        external_requests = []
        with site({"/bundle": (200, {"Content-Type": "text/javascript"}, "export {};")},
                  external_requests) as external:
            routes = {
                "/admin/": (200, {"Content-Type": "text/html"}, PAGE),
                "/admin/app.js": (302, {"Location": "next"}, ""),
                "/admin/next": (307, {"Location": external + "/bundle"}, ""),
                "/admin/app.css": (200, {"Content-Type": "text/css"}, "body{}"),
            }
            with site(routes, []) as origin:
                result = subprocess.run([sys.executable, CHECK, origin], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("跨源", result.stderr)
        self.assertEqual(external_requests, [])
