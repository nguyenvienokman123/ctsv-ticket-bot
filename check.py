import json
import os
from pathlib import Path

import requests

API_URL = "https://ctsv.hust.edu.vn/bknexus/Event/GetEvents"
PAGE_URL = "https://ctsv.hust.edu.vn/dat-ve"

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
HUST_TOKEN = os.environ["HUST_TOKEN"]
HUST_USERNAME = os.environ["HUST_USERNAME"]
STATE_FILE = Path("state.json")


def notify(text: str) -> None:
    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        data={"chat_id": CHAT_ID, "text": text},
        timeout=30,
    )
    r.raise_for_status()


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"initialized": False, "seen": [], "auth_alerted": False}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1))


def main() -> None:
    state = load_state()

    r = requests.post(
        API_URL,
        json={"Token": HUST_TOKEN, "UserName": HUST_USERNAME},
        headers={
            "User-Agent": "Mozilla/5.0",
            "Origin": "https://ctsv.hust.edu.vn",
            "Referer": PAGE_URL,
        },
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()

    # Token hết hạn hoặc bị từ chối: báo đúng 1 lần
    if data.get("RespCode") != 0:
        if not state["auth_alerted"]:
            notify(f"⚠️ Bot không đọc được dữ liệu ({data.get('RespText')}). "
                   "Có thể token hết hạn, hãy đăng nhập lại và cập nhật HUST_TOKEN.")
            state["auth_alerted"] = True
            save_state(state)
        return

    state["auth_alerted"] = False
    current = {str(e["Id"]): e.get("Title", "") for e in data["Events"]}

    # Lần đầu: chỉ ghi nhớ, không báo từng mục
    if not state["initialized"]:
        state["initialized"] = True
        state["seen"] = sorted(current)
        save_state(state)
        notify(f"✅ Bot đã chạy, đang theo dõi {len(current)} sự kiện hiện có.")
        return

    seen = set(state["seen"])
    for _id, title in current.items():
        if _id not in seen:
            notify(f"🎫 Có sự kiện mới: {title}\n{PAGE_URL}")
    state["seen"] = sorted(seen | set(current))
    save_state(state)


if __name__ == "__main__":
    main()
