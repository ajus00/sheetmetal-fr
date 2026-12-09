"""Run the feature-recognition web app offline, on this computer.

    python run_webapp.py          then open http://localhost:8000 (opens automatically)

Everything (OpenCASCADE WebAssembly, three.js) is in docs/, so no internet is needed.
The page must be served over http, not opened as a file, because it loads WebAssembly.
"""
import functools
import http.server
import mimetypes
import sys
import threading
import webbrowser
from pathlib import Path

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(__file__).parent / "docs"))
server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
url = f"http://localhost:{port}/"
print(f"Web app running at {url}  (Ctrl+C to stop)")
threading.Timer(0.5, lambda: webbrowser.open(url)).start()
try:
    server.serve_forever()
except KeyboardInterrupt:
    pass
