#!/usr/bin/env bash
# Serve the local OmniTools build (no Docker) on 127.0.0.1 and open it.
# Optional arg: a page to open, e.g. "pdf/compress-pdf" or "?q=trim".
# Build: cd ~/.local/share/omni-tools && npm install && npm run build

dist="$HOME/.local/share/omni-tools/dist"
port=8765
url="http://127.0.0.1:$port/${1#/}"

if ! ss -ltn "sport = :$port" | grep -q LISTEN; then
    setsid python3 - "$dist" "$port" >/dev/null 2>&1 <<'EOF' &
import http.server, os, sys

root, port = sys.argv[1], int(sys.argv[2])

class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      '.mjs': 'text/javascript', '.js': 'text/javascript',
                      '.wasm': 'application/wasm'}

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=root, **kw)

    def send_head(self):
        # SPA fallback: unknown paths load index.html so client routing works.
        path = self.translate_path(self.path)
        if not os.path.exists(path):
            self.path = '/index.html'
        return super().send_head()

http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()
EOF
    for _ in $(seq 20); do
        ss -ltn "sport = :$port" | grep -q LISTEN && break
        sleep 0.1
    done
fi

xdg-open "$url" >/dev/null 2>&1 &
