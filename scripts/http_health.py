"""Container health probe and internal endpoint used by deployment scripts."""
import ssl
import sys
import urllib.request

import unified_config


if __name__ == "__main__":
    settings = unified_config.get_http_settings()
    scheme = "https" if settings["cert"] else "http"
    port = settings["port"]
    if sys.argv[1:] == ["--endpoint"]:
        print(scheme, port)
    else:
        context = ssl._create_unverified_context() if settings["cert"] else None
        with urllib.request.urlopen(f"{scheme}://127.0.0.1:{port}/healthz", timeout=3, context=context):
            pass
