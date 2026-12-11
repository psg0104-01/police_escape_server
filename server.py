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
        "puzzle_set": 4,
        "locked": False,
        "started_at": 0,
        "finished_at": 0,
        "result": "",
        "progress": [{"tries": 0, "solved": False, "failed": False, "last_correct": None} for _ in range(5)],
        "submissions": [],
        "pages": [
            {
                "problem": "[용의자 진술 대조] 범인은 유나, 민재, 도현 중 한 명입니다. 다음 세 진술 중 참인 것은 정확히 두 개입니다.\n\n유나: ‘민재가 범인이다.’\n민재: ‘유나가 범인이다.’\n도현: ‘유나는 범인이 아니다.’\n\n범인의 사물함 번호를 입력하세요. 유나 2번 · 민재 8번 · 도현 5번",
                "answer": "8",
                "hints": ["용의자를 한 명씩 범인이라고 가정하고 각 진술의 참·거짓을 적어 보세요.", "도현이 범인이라면 참인 진술은 하나뿐입니다.", "민재가 범인일 때만 참인 진술이 두 개입니다. 민재의 사물함 번호를 입력하세요."]
            },
            {
                "problem": "[분실물 봉투] 봉투에 빨간 구슬 4개와 파란 구슬 2개가 있습니다. 눈을 감고 구슬 두 개를 차례로 꺼낼 때, 같은 색일 확률은 다음 중 어느 것일까요?\n\n후보: 5/15, 6/15, 7/15, 8/15\n기약분수의 분자를 입력하세요.",
                "answer": "7",
                "hints": ["전체 경우의 수는 구슬 6개 중 2개를 고르는 경우입니다.", "같은 색인 경우는 빨간 구슬 2개 또는 파란 구슬 2개를 고르는 경우입니다.", "확률은 7/15입니다. 기약분수의 분자를 입력하세요."]
            },
            {
                "problem": "[암호 수열] 수첩에 다음 숫자가 적혀 있습니다.\n\n2, 6, 12, 20, ?\n\n다음 수의 후보는 28, 30, 32, 34입니다. 규칙에 맞는 수를 고르고, 일의 자리 숫자를 입력하세요.",
                "answer": "0",
                "hints": ["숫자 사이의 차이를 살펴보세요.", "차이는 4, 6, 8로 2씩 커집니다.", "다음 차이는 10이므로 다음 수는 30입니다. 일의 자리 숫자를 입력하세요."]
            },
            {
                "problem": "[감시 카메라 기록] 두 감시 카메라가 오전 10시에 동시에 불빛을 냈습니다. 첫 번째 카메라는 8분마다, 두 번째 카메라는 14분마다 불빛을 냅니다.\n\n다음 동시 작동 시각 후보는 10:48, 10:52, 10:56, 11:00입니다. 맞는 시각을 찾고 분의 일의 자리 숫자를 입력하세요.",
                "answer": "6",
                "hints": ["두 카메라가 함께 작동하는 간격은 8과 14의 공배수입니다.", "가장 빠른 공통 작동 간격을 위해 최소공배수를 구하세요.", "최소공배수는 56분입니다. 다음 시각은 10시 56분이므로 분의 일의 자리 숫자는 6입니다."]
            },
            {
                "problem": "[최종 잠금장치] 앞의 네 수사 도구에서 얻은 숫자를 1번부터 4번 순서대로 이어 붙여 네 자리 암호를 만드세요.\n\n암호 네 자리를 입력하세요.",
                "answer": "8706",
                "hints": ["각 수사 도구가 요구한 숫자 한 자리씩을 적으세요.", "1번부터 4번까지의 답을 순서대로 이어 붙이세요.", "암호는 네 자리 숫자입니다."]
            }
        ]
    }

def load_state():
    if DATA.exists():
        try:
            data = json.loads(DATA.read_text(encoding="utf-8"))
            if isinstance(data.get("pages"), list) and len(data["pages"]) == 5:
                if data.get("puzzle_set") != 4:
                    fresh = default_state()
                    data["pages"] = fresh["pages"]
                    data["puzzle_set"] = 4
                    data["started_at"] = 0
                    data["finished_at"] = 0
                    data["result"] = ""
                    data["progress"] = fresh["progress"]
                    data["version"] = int(data.get("version", 1)) + 1
                data.setdefault("started_at", 0)
                data.setdefault("finished_at", 0)
                data.setdefault("result", "")
                data.setdefault("progress", [{"tries": 0, "solved": False, "failed": False, "last_correct": None} for _ in range(5)])
                data.setdefault("submissions", [])
                while len(data["progress"]) < 5:
                    data["progress"].append({"tries": 0, "solved": False, "failed": False, "last_correct": None})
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
            snapshot.pop("submissions", None)
            snapshot["all_assigned"] = presence_snapshot()["all_assigned"]
            return self.send_json(snapshot)
        if self.path == "/api/submissions":
            if not authorized(self):
                return self.send_json({"error": "관리자 인증이 필요합니다."}, 401)
            with LOCK:
                submissions = json.loads(json.dumps(STATE.get("submissions", [])))
            return self.send_json({"submissions": submissions})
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
            if self.path == "/api/start":
                with LOCK:
                    if not STATE.get("started_at"):
                        STATE["started_at"] = int(time.time() * 1000)
                        STATE["finished_at"] = 0
                        STATE["result"] = ""
                        STATE["version"] += 1
                        save_state()
                    snapshot = json.loads(json.dumps(STATE))
                snapshot.pop("submissions", None)
                return self.send_json(snapshot)
            if self.path == "/api/finish":
                outcome = str(body.get("outcome", ""))
                if outcome not in ("failed", "solved"):
                    return self.send_json({"error": "잘못된 게임 결과입니다."}, 400)
                with LOCK:
                    if not STATE.get("started_at"):
                        return self.send_json({"error": "게임이 시작되지 않았습니다."}, 409)
                    if not STATE.get("finished_at"):
                        STATE["finished_at"] = int(time.time() * 1000)
                        STATE["result"] = outcome
                        STATE["version"] += 1
                        save_state()
                    snapshot = json.loads(json.dumps(STATE))
                snapshot.pop("submissions", None)
                return self.send_json(snapshot)
            if self.path == "/api/answer":
                try:
                    n = int(body.get("page", 0))
                except (TypeError, ValueError):
                    n = 0
                if n < 1 or n > 5:
                    return self.send_json({"error": "잘못된 화면 번호입니다."}, 400)
                with LOCK:
                    if not STATE.get("started_at"):
                        return self.send_json({"error": "게임이 시작되지 않았습니다."}, 409)
                    if STATE.get("finished_at") or time.time() * 1000 >= STATE["started_at"] + 15 * 60 * 1000:
                        return self.send_json({"error": "게임이 종료되었습니다."}, 409)
                    progress = STATE.setdefault("progress", [{"tries": 0, "solved": False, "failed": False, "last_correct": None} for _ in range(5)])
                    item = progress[n - 1]
                    if item.get("solved") or item.get("failed"):
                        return self.send_json({"error": "이 화면은 이미 완료되었습니다."}, 409)
                    correct = str(body.get("answer", "")).strip().casefold() == str(STATE["pages"][n - 1].get("answer", "")).strip().casefold()
                    submitted_at = int(time.time() * 1000)
                    submissions = STATE.setdefault("submissions", [])
                    submissions.append({
                        "at": submitted_at,
                        "page": n,
                        "screen": str(body.get("screen", ""))[:80],
                        "answer": str(body.get("answer", ""))[:500],
                        "correct": correct
                    })
                    del submissions[:-500]
                    item["last_correct"] = correct
                    if correct:
                        item["solved"] = True
                    else:
                        item["tries"] = int(item.get("tries", 0)) + 1
                        if item["tries"] >= 4:
                            item["failed"] = True
                    if n == 5 and item.get("solved"):
                        STATE["finished_at"] = submitted_at
                        STATE["result"] = "solved"
                    elif n == 5 and item.get("failed"):
                        STATE["finished_at"] = submitted_at
                        STATE["result"] = "failed"
                    STATE["version"] += 1
                    save_state()
                    snapshot = json.loads(json.dumps(STATE))
                snapshot.pop("submissions", None)
                return self.send_json({"state": snapshot, "correct": correct})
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
                    STATE["started_at"] = 0
                    STATE["finished_at"] = 0
                    STATE["result"] = ""
                    STATE["progress"] = [{"tries": 0, "solved": False, "failed": False, "last_correct": None} for _ in range(5)]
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
