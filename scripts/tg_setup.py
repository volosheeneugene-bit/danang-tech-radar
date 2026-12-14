"""Проверка Telegram-бота и автоопределение chat_id.

Порядок:
  1. Создай бота у @BotFather и вставь токен в .env (TG_BOT_TOKEN).
  2. Напиши своему боту любое сообщение (например /start).
  3. Запусти:
        python scripts/tg_setup.py --write
     Скрипт проверит токен, найдёт chat_id, запишет его в .env и отправит тест.

Без --write только показывает, что нашёл.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests  # noqa: E402

ENV_PATH = ROOT / ".env"
API = "https://api.telegram.org/bot{token}/{method}"


def read_env() -> dict[str, str]:
    data: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip()
    return data


def write_env_value(key: str, value: str) -> None:
    text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
    line = f"{key}={value}"
    if pattern.search(text):
        text = pattern.sub(line, text)
    else:
        text = text.rstrip("\n") + "\n" + line + "\n"
    ENV_PATH.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Проверка Telegram-бота")
    parser.add_argument("--write", action="store_true", help="записать chat_id в .env")
    parser.add_argument("--token", help="токен, если не хочешь хранить его в .env")
    parser.add_argument("--chat-id", help="указать chat_id вручную, без чтения сообщений")
    args = parser.parse_args()

    env = read_env()
    token = (args.token or env.get("TG_BOT_TOKEN") or "").strip()
    if not token:
        sys.exit(
            "Нет TG_BOT_TOKEN.\n"
            "Создай бота у @BotFather, вставь токен в .env (строка TG_BOT_TOKEN=) и повтори."
        )

    try:
        me = requests.get(API.format(token=token, method="getMe"), timeout=15).json()
    except requests.RequestException as exc:
        sys.exit(f"Нет связи с Telegram: {exc}")

    if not me.get("ok"):
        sys.exit(f"Токен не принят: {me.get('description')}")

    bot = me["result"]
    print(f"Бот: @{bot.get('username')} ({bot.get('first_name')})")

    chat_id: int | None = None
    if args.chat_id:
        chat_id = int(args.chat_id)
    elif env.get("TG_CHAT_ID"):
        chat_id = int(env["TG_CHAT_ID"])
        print(f"TG_CHAT_ID уже задан в .env: {chat_id}")

    if chat_id is None:
        # Если на боте висит мини-апп, у него может быть активный webhook.
        # В этом случае getUpdates не работает, и трогать webhook нельзя:
        # его secret_token не возвращается, восстановить не получится.
        try:
            hook = requests.get(
                API.format(token=token, method="getWebhookInfo"), timeout=15
            ).json()
        except requests.RequestException as exc:
            sys.exit(f"Не удалось проверить webhook: {exc}")

        webhook_url = (hook.get("result") or {}).get("url") or ""
        if webhook_url:
            sys.exit(
                "На боте активен webhook (обычно так работает мини-апп):\n"
                f"  {webhook_url}\n\n"
                "getUpdates в этом режиме недоступен, а удалять webhook нельзя — "
                "потеряется secret_token и мини-апп перестанет проверять подписи.\n\n"
                "Два безопасных пути:\n"
                "  1) взять chat_id из настроек мини-аппа или у @userinfobot "
                "и передать: --chat-id 123456789 --write\n"
                "  2) завести отдельного бота под монитор (30 секунд у @BotFather) — "
                "так чище, и лимиты не пересекаются."
            )

        try:
            updates = requests.get(
                API.format(token=token, method="getUpdates"), timeout=15
            ).json()
        except requests.RequestException as exc:
            sys.exit(f"Не удалось получить сообщения: {exc}")

        chats: dict[int, str] = {}
        for upd in updates.get("result", []):
            msg = upd.get("message") or upd.get("channel_post") or {}
            chat = msg.get("chat") or {}
            if chat.get("id"):
                name = (
                    chat.get("title")
                    or chat.get("username")
                    or " ".join(filter(None, [chat.get("first_name"), chat.get("last_name")]))
                    or "без имени"
                )
                chats[chat["id"]] = name

        if not chats:
            sys.exit(
                "Бот ещё не получал сообщений.\n"
                f"Открой https://t.me/{(bot.get('username') or '').lstrip('@')} , нажми Start\n"
                "и запусти скрипт снова."
            )

        print("Найденные чаты:")
        for cid, name in chats.items():
            print(f"  {cid} — {name}")
        chat_id = list(chats)[-1]

    if args.write:
        write_env_value("TG_CHAT_ID", str(chat_id))
        print(f"TG_CHAT_ID={chat_id} записан в .env")

    text = "✅ <b>Монитор на связи</b>\nЭто тестовое сообщение от Da Nang Tech Radar."
    resp = requests.post(
        API.format(token=token, method="sendMessage"),
        json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
        timeout=15,
    ).json()

    if resp.get("ok"):
        print(f"Тестовое сообщение отправлено в {chat_id} — проверь Telegram.")
    else:
        print(f"Сообщение не ушло: {resp.get('description')}")


if __name__ == "__main__":
    main()
