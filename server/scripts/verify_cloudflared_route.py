import sys, json
import urllib.request
BASE = "http://127.0.0.1:5000"

def get(path):
    try:
        with urllib.request.urlopen(BASE + path, timeout=5) as r:
            return r.getcode(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return None, str(e)

def post(path):
    try:
        req = urllib.request.Request(BASE + path, method="POST", data=b"{}")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.getcode(), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return None, str(e)

for path in [
    "/api/cloudflared/status",
    "/api/devspace/status",
]:
    code, body = get(path)
    print(f"\n=== GET {path} -> HTTP {code} ===")
    try:
        print(json.dumps(json.loads(body), indent=2, ensure_ascii=False))
    except Exception:
        print(body[:500])

print("\n=== POST /api/cloudflared/start (idempotent) ===")
code, body = post("/api/cloudflared/start")
print(f"HTTP {code}")
print(body[:500])