"""텔레그램 봇 알림 모듈.

환경변수:
    TELEGRAM_BOT_TOKEN — BotFather 에서 발급받은 봇 토큰
    TELEGRAM_CHAT_ID   — 알림을 받을 채팅 ID (개인 또는 그룹)

토큰/ID 가 없으면 조용히 무시한다 (오류 안 발생).
"""

import json
import os
import urllib.error
import urllib.request


def send_telegram(message: str) -> bool:
    """텔레그램 메시지 전송. 성공 시 True, 토큰 미설정/실패 시 False."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True,
    }
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return False
