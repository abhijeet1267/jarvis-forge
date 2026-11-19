import http.server
import os
import time

BASE = "/tmp/idem_harness"
MODE = os.path.join(BASE, "mode")
PORTF = os.path.join(BASE, "port")
KEYS = os.path.join(BASE, "keys")

def cur_mode():
    try:
        with open(MODE) as f:
            return f.read().strip()
    except Exception:
        return "success"

OK_CMD = b'{"reply":"The sun is a star.","model_used":"harness-model","intent":"general","decision":"EXECUTE","session_id":"SESS-harness"}'
PROVIDER_FAIL = b'{"detail":"No active credentials for provider: openai"}'

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def record_key(self):
        # "NONE" records an absent header; an empty value would be
        # indistinguishable from a blank line in the file.
        key = self.headers.get("Idempotency-Key")
        with open(KEYS, "a") as f:
            f.write((key if key is not None else "NONE") + "\n")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        _ = self.rfile.read(length)  # drain body
        if self.path != "/command":
            self.send_response(404); self.end_headers(); return
        self.record_key()
        if cur_mode() == "provider_fail":
            body = PROVIDER_FAIL
            self.send_response(503)
        else:
            body = OK_CMD
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        # Record the key too (as NONE) so a check can prove unrelated routes
        # do not carry it, then answer a minimal /health.
        self.record_key()
        body = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

def main():
    os.makedirs(BASE, exist_ok=True)
    open(KEYS, "w").close()
    with open(MODE, "w") as f:
        f.write("success")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    with open(PORTF, "w") as f:
        f.write(str(port))
    print(f"idem-backend-on-port {port}", flush=True)
    srv.serve_forever()

if __name__ == "__main__":
    main()
