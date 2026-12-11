#!/usr/bin/env python3
# a-Shell / iPad용 로컬 방탈출 서버
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
import json
import socket
import threading
import os
import sys
import time
import secrets
import hmac

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(ROOT)))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATA = DATA_DIR / "game_data.json"
LOCK = threading.Lock()

def default_state():
    return {
        "version": 1,
        "locked": False,
        "pages": [
            {"problem": "", "answer": "", "hints": ["", "", ""]}
            for _ in range(5)
        ]
    }

def load_state():
    if DATA.exists():
        try:
            data = json.loads(DATA.read_text(encoding="utf-8"))
            if isinstance(data.get("pages"), list) and len(data["pages"]) == 5:
                return data
        except Exception as exc:
            print("저장 데이터 읽기 실패:", exc)
    return default_state()

STATE = load_state()
CLIENTS = {}
PRESENCE_TIMEOUT = 20
PRESENCE_RETENTION = 90
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
if not ADMIN_PASSWORD:
    ADMIN_PASSWORD = secrets.token_urlsafe(18)
    print("[관리자 비밀번호] ADMIN_PASSWORD 환경 변수를 설정하지 않아 임시 비밀번호를 발급했습니다:", ADMIN_PASSWORD)

def authorized(handler):
    supplied = handler.headers.get("X-Admin-Password", "")
    return bool(supplied) and hmac.compare_digest(supplied, ADMIN_PASSWORD)

def presence_snapshot():
    now = time.time()
    with LOCK:
        for screen_id, client in list(CLIENTS.items()):
            if now - client["last_seen"] > PRESENCE_RETENTION:
                del CLIENTS[screen_id]
        online = [c for c in CLIENTS.values() if now - c["last_seen"] <= PRESENCE_TIMEOUT]
        slots = []
        for page in range(1, 6):
            assigned = [c for c in online if not c["admin"] and c["page"] == page]
            slots.append({"key": f"page-{page}", "label": f"{page}번 화면", "screen": assigned[0]["screen"][-6:] if assigned else None, "count": len(assigned)})
        admins = [c for c in online if c["admin"]]
        slots.append({"key": "admin", "label": "관리자 화면", "screen": admins[0]["screen"][-6:] if admins else None, "count": len(admins)})
        clients = [{
            "screen": c["screen"][-6:],
            "admin": c["admin"],
            "page": c["page"],
            "online": now - c["last_seen"] <= PRESENCE_TIMEOUT,
            "last_seen_seconds": max(0, int(now - c["last_seen"])),
            "started": c["started"]
        } for c in sorted(CLIENTS.values(), key=lambda c: c["last_seen"], reverse=True)]
    return {"clients": clients, "slots": slots, "all_assigned": all(slot["count"] == 1 for slot in slots)}

class ReusableHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/api/health":
            return self.send_json({"ok": True})
        if self.path == "/api/state":
            with LOCK:
                snapshot = json.loads(json.dumps(STATE))
            snapshot["all_assigned"] = presence_snapshot()["all_assigned"]
            return self.send_json(snapshot)
        if self.path == "/api/clients":
            return self.send_json(presence_snapshot())
        if self.path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        try:
            if self.path == "/api/login":
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                if hmac.compare_digest(str(body.get("password", "")), ADMIN_PASSWORD):
                    return self.send_json({"ok": True})
                return self.send_json({"error": "비밀번호가 올바르지 않습니다."}, 401)
            if self.path in ("/api/page", "/api/lock", "/api/reset") and not authorized(self):
                return self.send_json({"error": "관리자 인증이 필요합니다. 관리자 비밀번호를 확인하세요."}, 401)
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/presence":
                screen_id = str(body.get("screen", ""))[:80]
                if not screen_id:
                    return self.send_json({"error": "화면 ID가 필요합니다."}, 400)
                try:
                    page = int(body.get("page", 5))
                except (TypeError, ValueError):
                    page = 5
                with LOCK:
                    CLIENTS[screen_id] = {
                        "screen": screen_id,
                        "page": min(5, max(1, page)),
                        "admin": bool(body.get("admin")),
                        "started": bool(body.get("started")),
                        "last_seen": time.time()
                    }
                return self.send_json({"ok": True, **presence_snapshot()})
            with LOCK:
                if self.path == "/api/page":
                    n = int(body.get("page", 0))
                    if n < 1 or n > 5:
                        return self.send_json({"error": "잘못된 페이지 번호입니다."}, 400)
                    hints = body.get("hints", ["", "", ""])
                    hints = (list(hints) + ["", "", ""])[:3]
                    STATE["pages"][n - 1] = {
                        "problem": str(body.get("problem", ""))[:10000],
                        "answer": str(body.get("answer", ""))[:500],
                        "hints": [str(x)[:3000] for x in hints]
                    }
                elif self.path == "/api/lock":
                    STATE["locked"] = bool(body.get("locked"))
                elif self.path == "/api/reset":
                    STATE["version"] += 1
                    save_state()
                    return self.send_json({"ok": True, "version": STATE["version"]})
                else:
                    return self.send_json({"error": "알 수 없는 API 요청입니다."}, 404)
                STATE["version"] += 1
                save_state()
                snapshot = json.loads(json.dumps(STATE))
            return self.send_json(snapshot)
        except Exception as exc:
            return self.send_json({"error": str(exc)}, 400)

    def log_message(self, fmt, *args):
        print("[접속]", self.client_address[0], fmt % args)

def save_state():
    DATA.write_text(json.dumps(STATE, ensure_ascii=False, indent=2), encoding="utf-8")

def get_lan_ip():
    # 외부 통신을 실제로 보내지 않고 iPad가 사용하는 네트워크 인터페이스 주소를 확인
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print("\n======================================")
    print("       수사 방탈출 서버")
    print("======================================")
    print(f"서버 파일 위치: {ROOT}")
    print(f"접속 포트: {port}")
    print("\n[이 iPad에서 접속]")
    print(f"http://127.0.0.1:{port}")
    print(f"http://localhost:{port}")
    ip = get_lan_ip()
    print("\n[같은 Wi-Fi에 연결된 다른 기기 접속 주소]")
    if ip:
        print(f"http://{ip}:{port}")
    else:
        print("Wi-Fi IP를 자동으로 찾지 못했습니다.")
        print("iPad 설정 > Wi-Fi > 연결된 네트워크의 정보(i)에서 IP 주소를 확인하세요.")
        print(f"http://아이패드의-IP주소:{port}")
    print("\n서버를 종료하려면 Ctrl+C를 누르세요.")
    print("======================================\n")
    try:
        server = ReusableHTTPServer(("0.0.0.0", port), Handler)
        print("서버 실행 성공! Safari에서 위 주소로 접속하세요.\n")
        server.serve_forever()
    except OSError as exc:
        print("\n서버 실행 실패:", exc)
        print("포트가 사용 중이면 다음처럼 다른 포트를 사용해 보세요:")
        print("PORT=8080 python3 server.py")
