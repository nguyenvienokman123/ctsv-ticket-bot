import re
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

API_URL = "https://ctsv.hust.edu.vn/bknexus/Event/GetEvents"
PAGE_URL = "https://ctsv.hust.edu.vn/dat-ve"

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
HUST_TOKEN = os.environ["HUST_TOKEN"]
HUST_USERNAME = os.environ["HUST_USERNAME"]
STATE_FILE = Path("state.json")

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
REPORT_HOUR = 20      # giờ gửi báo cáo hằng ngày (giờ Việt Nam)
REMIND_HOURS = 6      # còn lỗi thì nhắc lại sau từng này giờ
FAILS_BEFORE_ALERT = 3  # lỗi mạng/web: báo sau 3 lần liên tiếp


def notify(text: str) -> bool:
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            data={"chat_id": CHAT_ID, "text": text[:4000]},
            timeout=30,
        )
        r.raise_for_status()
        return True
    except requests.RequestException as e:
        # Không in e: nội dung lỗi có thể chứa token bot
        print("Không gửi được Telegram:", type(e).__name__)
        return False


def token_from_telegram():
    """Lấy token 32 ký tự mới nhất bạn gửi vào chat với bot (Telegram giữ tin ~24h)."""
    try:
        r = requests.get(
            f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
            params={"limit": 100},
            timeout=30,
        )
        r.raise_for_status()
        found = None
        for u in r.json().get("result", []):
            m = u.get("message") or {}
            if str(m.get("chat", {}).get("id")) != str(CHAT_ID):
                continue
            hit = re.search(r"\b[0-9A-Fa-f]{32}\b", m.get("text") or "")
            if hit:
                found = hit.group(0)
        return found
    except Exception:
        return None


def load_state() -> dict:
    state = {
        "initialized": False, "seen": [], "auth_alerted": False,
        "fails": 0, "error": "", "last_alert": "",
        "new_today": [], "last_report": "", "count": 0,
    }
    if STATE_FILE.exists():
        state.update(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    return state


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def fetch_events():
    """Trả về (sự_kiện, loại_lỗi, mô_tả_lỗi)."""
    # Ưu tiên token bạn vừa gửi vào Telegram, không có thì dùng secret HUST_TOKEN
    token = token_from_telegram() or HUST_TOKEN
    try:
        r = requests.post(
            API_URL,
            json={"Token": token, "UserName": HUST_USERNAME},
            headers={
                "User-Agent": "Mozilla/5.0",
                "Origin": "https://ctsv.hust.edu.vn",
                "Referer": PAGE_URL,
            },
            timeout=30,
        )
        r.raise_for_status()
        data = r.json()
        if data.get("RespCode") != 0:
            return None, "auth", str(data.get("RespText"))
        return {str(e["Id"]): e.get("Title") or "" for e in data["Events"]}, "", ""
    except requests.HTTPError as e:
        return None, "web", f"Trang HUST trả về mã {e.response.status_code}"
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as e:
        return None, "web", f"Không đọc được trang HUST ({type(e).__name__})"


def handle_error(state: dict, kind: str, detail: str, now: datetime) -> None:
    state["error"] = detail
    if kind == "web":
        state["fails"] = min(state["fails"] + 1, FAILS_BEFORE_ALERT)
        if state["fails"] < FAILS_BEFORE_ALERT:
            return

    last = state["last_alert"]
    due = (
        not last
        or (kind == "auth" and not state["auth_alerted"])
        or now - datetime.fromisoformat(last) >= timedelta(hours=REMIND_HOURS)
    )
    if not due:
        return

    if kind == "auth":
        text = (f"⚠️ Bot không đọc được dữ liệu ({detail}). Có thể token hết hạn: "
                "hãy đăng nhập lại CTSV, lấy token mới (cookie TokenBKNexus) "
                "rồi gửi riêng chuỗi 32 ký tự đó vào chat này.")
    else:
        text = f"⚠️ Bot lỗi {FAILS_BEFORE_ALERT} lần liên tiếp: {detail}"
    if notify(text):
        state["last_alert"] = now.isoformat(timespec="seconds")
        state["auth_alerted"] = kind == "auth"


def handle_events(state: dict, current: dict) -> None:
    if state["last_alert"] or state["auth_alerted"]:
        if notify("✅ Bot đã đọc lại được dữ liệu."):
            state["last_alert"] = ""
            state["auth_alerted"] = False
    state["fails"], state["error"] = 0, ""
    state["count"] = len(current)

    if not state["initialized"]:
        if notify(f"✅ Bot đã chạy, đang theo dõi {len(current)} sự kiện hiện có."):
            state["initialized"] = True
            state["seen"] = sorted(current)
        return

    seen = set(state["seen"])
    for _id, title in current.items():
        # Chỉ ghi nhớ khi đã gửi được, để lần sau gửi lại nếu Telegram lỗi
        if _id not in seen and notify(f"🎫 Có sự kiện mới: {title}\n{PAGE_URL}"):
            seen.add(_id)
            state["new_today"].append(title)
    state["seen"] = sorted(seen)


def daily_report(state: dict, now: datetime) -> None:
    today = now.date().isoformat()
    if now.hour < REPORT_HOUR or state["last_report"] == today:
        return
    lines = [f"📋 Báo cáo ngày {now:%d/%m}"]
    if state["error"]:
        lines.append(f"❌ Lần kiểm tra gần nhất bị lỗi: {state['error']}")
    else:
        lines.append(f"✅ Bot hoạt động, trang có {state['count']} sự kiện.")
    if state["new_today"]:
        lines.append(f"Sự kiện mới từ báo cáo trước: {len(state['new_today'])}")
        lines += [f"• {t}" for t in state["new_today"]]
    else:
        lines.append("Không có sự kiện mới từ báo cáo trước.")
    if notify("\n".join(lines)):
        state["last_report"] = today
        state["new_today"] = []


def main() -> None:
    state = load_state()
    now = datetime.now(TZ)
    current, kind, detail = fetch_events()
    if current is None:
        handle_error(state, kind, detail, now)
    else:
        handle_events(state, current)
    daily_report(state, now)
    save_state(state)


if __name__ == "__main__":
    main()
