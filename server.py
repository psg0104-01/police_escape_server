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
        "puzzle_set": 5,
        "locked": False,
        "started_at": 0,
        "finished_at": 0,
        "result": "",
        "progress": [{"tries": 0, "solved": False, "failed": False, "last_correct": None} for _ in range(5)],
        "submissions": [],
        "pages": [
            {
                "problem": "[변조된 금고 기록] 금고 코드는 서로 다른 1~9 숫자 다섯 자리 abcde입니다. 다음 조건을 모두 만족하는 코드를 입력하세요.\n\na+b=11\nc+d=10\nb=2d\na<c\nc는 짝수\na>d\ne=a-b\n\n코드에는 같은 숫자가 없습니다. 답은 abcde 순서의 다섯 자리 숫자입니다.",
                "answer": "74823",
                "hints": ["b와 a를 d로 나타낸 뒤 c와 비교하세요.", "a<c와 a>d를 함께 쓰면 d는 2 또는 3만 가능합니다.", "c가 짝수라는 조건으로 d를 고른 뒤 a,b,c,d,e 순서로 적으세요."]
            },
            {
                "problem": "[증거물 표본 분석] 번호 1부터 10까지 적힌 카드가 한 장씩 있습니다. 세 장을 동시에 뽑을 때 세 번호의 합이 3의 배수일 확률을 기약분수로 구하세요.\n\n답안 입력: 기약분자의 분자와 분모를 각각 두 자리로 적어 이어 붙이세요. 예를 들어 7/20이면 0720입니다.",
                "answer": "0720",
                "hints": ["카드 번호를 3으로 나눈 나머지 0, 1, 2로 분류하세요.", "합이 3의 배수인 경우는 나머지가 모두 같거나 0·1·2가 하나씩인 경우입니다.", "유리수 확률은 42/120=7/20입니다. 두 자리씩 이어 쓰세요."]
            },
            {
                "problem": "[암호 수열 복원] 수첩의 수열은 다음과 같습니다.\n\n4, 10, 18, 28, 40, ?, ?\n\n연속한 두 항의 차이가 일정한 규칙으로 커집니다. 다음 두 항을 순서대로 이어 붙여 네 자리 숫자로 입력하세요.",
                "answer": "5470",
                "hints": ["각 항 사이의 차이를 차례로 구하세요.", "차이는 6, 8, 10, 12로 2씩 커집니다.", "다음 차이는 14와 16입니다. 두 항을 이어 붙이세요."]
            },
            {
                "problem": "[세 감시 장치의 동시 작동] 세 장치가 다음 간격으로 작동합니다.\n\nA: 24분마다\nB: 40분마다\nC: 54분마다\n\n세 장치가 오전 8시에 동시에 작동했습니다. 다음으로 동시에 작동하는 시각을 24시간제로 HHMM 네 자리로 입력하세요. 날짜가 바뀌어도 네 자리만 입력합니다.",
                "answer": "0200",
                "hints": ["분 간격 24, 40, 54의 최소공배수를 구하세요.", "소인수분해한 뒤 각 소수의 가장 큰 지수를 취해 최소공배수를 구합니다.", "최소공배수는 1080분, 즉 18시간입니다. 08:00에서 18시간 뒤를 계산하세요."]
            },
            {
                "problem": "[최종 잠금장치] 앞의 네 도구에서 얻은 답을 1번부터 4번까지 순서대로 이어 붙이세요.\n\n답안 형식은 17자리 숫자입니다. 앞의 답에서 요구한 0도 빼지 마세요.",
                "answer": "74823072054700200",
                "hints": ["각 도구의 답 길이는 5자리, 4자리, 4자리, 4자리입니다.", "2번 답은 분자와 분모를 각각 두 자리로 적으므로 앞자리 0도 필요합니다.", "1~4번 답을 순서대로 붙이고, 선행 0을 유지하세요."]
            }
        ]
    }

def load_state():
    if DATA.exists():
        try:
            data = json.loads(DATA.read_text(encoding="utf-8"))
            if isinstance(data.get("pages"), list) and len(data["pages"]) == 5:
                if data.get("puzzle_set") != 5:
                    fresh = default_state()
                    data["pages"] = fresh["pages"]
                    data["puzzle_set"] = 5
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
