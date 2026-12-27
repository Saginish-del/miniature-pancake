# tg-scout — Контур 2 (MTProto / Kurigram, read-only)

Лёгкий read-only скрипт для:
1. Чтения последних 100 сообщений в 10 приоритетных чатах (без рассылки, без автоподписки, паузы 2–5 сек, обработка `FloodWait`) с подсчётом доли заказов по маркерам и 3 свежими примерами → `chats_audit.json`.
2. Вызова `channels.getChannelRecommendations` для `@Vakansii_TehSpecialists`, `@job_developer`, `@program_job` → `recommended_channels.json` (для последующей проверки через `/s/`).

## Файлы
- `mtproto_scout.py` — основной скрипт
- `.env.example` — шаблон переменных окружения
- `low_density_watch.txt` — каналы с низкой плотностью (1/10)
- `channels.md` / `channels.json` — отобранные каналы и `chats_to_check_later`
- `skipped.txt` — отсеянные адреса

## Установка и запуск

```bash
cd ~/projects/tg-scout
python3 -m venv .venv
source .venv/bin/activate
pip install kurigram tgcrypto

cp .env.example .env
# заполни TG_API_ID и TG_API_HASH в .env (my.telegram.org)

python3 mtproto_scout.py
```

Дополнительные флаги:
- `python3 mtproto_scout.py --only-chats` — проверить только 10 приоритетных чатов (`chats_audit.json`)
- `python3 mtproto_scout.py --only-recs` — забрать только рекомендации каналов (`recommended_channels.json`)
- `python3 mtproto_scout.py --search-channels` — глобальный поиск каналов через `messages.searchGlobal` (`broadcasts_only=True`, паузы 3–6 сек, исключает `skipped.txt` и `exchange_feeds.txt`) → `search_found_channels.json`
- `python3 mtproto_scout.py --search-hashtags` — поиск каналов по хештегам через `channels.SearchPosts(hashtag=...)` (за последние 45 дней, паузы 3–5 сек, обработка `FloodWait` и `PREMIUM_ACCOUNT_REQUIRED`) → `hashtag_found_channels.json`
- `python3 mtproto_scout.py --search-hashtags --hashtags tag1,tag2` — то же самое со своими хештегами (можно без `#`)
- `python3 mtproto_scout.py --dump-candidates` — выгрузить последние 300 сообщений из `@itmankz`, `@it_freelance`, `@freelance_chat_it`, `@python_zakazy`, `@js_freelance` (с `NFKC`-нормализацией, фильтром шума и проверкой прямых `@контактов`) → `chats_candidates.json`
