# Где это живёт и как отвязаться от компьютера

## Как сейчас

- Код: папка `market-monitor/` на твоём Mac.
- Процесс: `python main.py --serve` — опрос Chợ Tốt + дашборд.
- Данные: `market-monitor/data/listings.db` (SQLite, один файл).
- Telegram: бот — это просто процесс, который дёргает Bot API. Сообщения хранятся на серверах Telegram, поэтому на телефоне они останутся, даже если Mac выключен. Но **новые объявления опрашивать будет некому**, пока процесс не запущен.

## Три варианта «без моего компьютера»

| Вариант | Цена | Плюсы | Минусы |
|---|---|---|---|
| **VPS** (Hetzner, DigitalOcean, Contabo) | €4–6/мес | 24/7, ноль обслуживания, бэкап в Telegram | Датацентр-IP. Для Chợ Tốt не важно, для Facebook позже понадобится прокси |
| **Мини-ПК / Mac mini дома** | $120–180 разово + свет | Домашний вьетнамский IP — лучший вариант под Facebook | Нужно один раз настроить и держать включённым |
| **NAS / Raspberry Pi**, если уже есть | 0 | Бесплатно | Нужен опыт в Linux |

**Рекомендация:** начать с VPS за €4 — это быстрее всего и не требует железа. Когда дойдём до Facebook Marketplace, либо добавим резидентный прокси (~$3–8/мес), либо перенесём FB-часть на домашнюю коробку.

Хороший бесплатный вариант — **Oracle Cloud Free Tier** (ARM-инстанс бессрочно бесплатно), но регистрация требует карту и иногда капризничает.

## Путь А: VPS (Ubuntu 24.04)

### 1. Создать сервер

- Hetzner Cloud → CX22, регион Singapore (~€3.79/мес), Ubuntu 24.04.
- Или DigitalOcean → Basic Droplet, Singapore, $6/мес.
- Или вьетнамский провайдер (Vietnix, AZDIGI) — оплата локальной картой, ~150–250 тыс. ₫/мес.

Запиши IP и добавь свой SSH-ключ.

### 2. Скопировать проект с Mac

```bash
rsync -avz --exclude .venv --exclude data --exclude __pycache__ \
  "./market-monitor/" root@SERVER_IP:/opt/market-monitor/
```

### 3. Настроить `.env` на сервере

```bash
ssh root@SERVER_IP
cd /opt/market-monitor
cp .env.example .env
nano .env      # вписать TG_BOT_TOKEN и TG_CHAT_ID
```

### 4. Установить сервис

```bash
cd /opt/market-monitor
sudo bash deploy/install.sh
```

Скрипт создаст пользователя `radar`, окружение, systemd-сервис с автоперезапуском и ежедневный бэкап в 03:30.

### 5. Проверить

```bash
systemctl status market-monitor
journalctl -u market-monitor -f
sudo -u radar /opt/market-monitor/.venv/bin/python main.py --test-tg
```

### 6. Дашборд с телефона

Не открывай порт в интернет. Проще и безопаснее — Tailscale:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
tailscale up
```

В `.env` поставь `WEB_HOST=0.0.0.0`, затем:

```bash
ufw allow in on tailscale0 to any port 8090
systemctl restart market-monitor
```

Теперь дашборд доступен с телефона по адресу `http://100.x.x.x:8090` в любой сети.

## Путь Б: Docker

Если на сервере есть Docker:

```bash
cd /opt/market-monitor
docker compose up -d --build
docker compose logs -f
```

База лежит в томе `radar-data`, порт 8090 слушает только localhost.

## Где хранятся данные

- На VPS: `/opt/market-monitor/data/listings.db` (в Docker — том `radar-data`).
- Бэкапы: `/opt/market-monitor/data/backups/listings-*.db.gz`, 14 последних.
- Каждую ночь свежий снимок приходит в Telegram как файл — так база переживёт потерю сервера.

Восстановление:

```bash
systemctl stop market-monitor
gunzip -c listings-YYYYMMDD-HHMM.db.gz > /opt/market-monitor/data/listings.db
chown radar:radar /opt/market-monitor/data/listings.db
systemctl start market-monitor
```

## Переезд с Mac на сервер без спама

Скопируй базу вместе с кодом, чтобы сервис не считал все текущие объявления новыми:

```bash
scp market-monitor/data/listings.db root@SERVER_IP:/opt/market-monitor/data/
```

Иначе первый запуск на сервере сработает как базовая линия — вреда нет, просто пропустит текущую выдачу без уведомлений.
