import logging
import os

import requests

logger = logging.getLogger(__name__)


class TelegramNotificationError(Exception):
    pass


def send_telegram_notification(message: str) -> None:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not bot_token or not chat_id:
        logger.warning(
            "Telegram notification skipped: TELEGRAM_BOT_TOKEN "
            "or TELEGRAM_CHAT_ID not configured."
        )
        return

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": message,
        "parse_mode": "HTML",
    }

    try:
        response = requests.post(url, json=payload, timeout=10)
    except requests.RequestException as e:
        logger.error(
            "Failed to send Telegram notification: %s", type(e).__name__
        )
        raise TelegramNotificationError(type(e).__name__) from None

    if response.ok:
        return

    logger.error(
        "Telegram notification rejected with status %s", response.status_code
    )
    if response.status_code == 429 or response.status_code >= 500:
        raise TelegramNotificationError(f"HTTP {response.status_code}")
