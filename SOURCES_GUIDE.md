# Руководство по источникам и фильтрам tg-scout v5 (Direct AI-Swarm • 0 бирж • USD → карта KZ)

В версии **v5** добавлен основной режим **Direct AI-Swarm** (`--us-swarm-direct`, пресет `us_ai_swarm_direct`, `DEFAULT_US_DIRECT_SWARM_SOURCES`):
- **15 прямых Discourse-сообществ (`us_direct_sources_catalog.json` / `us_discourse_orders_fetcher.py`)**: `n8n_jobs`, `make_hire`, `discourse_marketplace`, `threejs_jobs`, `babylon_services`, `frappe_jobs`, `weweb_jobs`, `shopify_jobs`, `activepieces_mkt`, `latenode_hire`, `playcanvas_jobs`, `roots_jobs`, `juce_jobs`, `anvil_jobs`, `hugo_services` + `hn_contract` (`SEEKING FREELANCER`) + `github_fiat`.
- **0 фриланс-бирж по умолчанию** (`us_kz_card_payout_guard.py` блокирует Upwork, Fiverr, Freelancer.com, Toptal, FL.ru, Kwork, Contra и др.).
- **0 PayPal-only / US-domestic / Stripe-Connect-only / DataAnnotation** — только прямые клиенты с выводом USD на карту КЗ через Wise / Paysend / Remitly / Visa Direct / Payoneer / SWIFT.
- **0 вакансий в штат** (`us_freelance_gig_filter.py`) и **0 не-роевых задач** (`ai_swarm_niche_scorer.py`).

В версии **v3/v4** также сохранены контуры Zero-KYC/Crypto/KZT и расширенный список US RSS/API досок (opt-in через `--sources`).

---

## 1. Чистая линейка источников (Live Audited — 0 `PURGE_KYC_WALL`)

1. **`superteam` (Superteam Earn — `bounty`)** — 100% чистота. Прямые крипто-баунти в USDC / USDG / SOL без KYC.
2. **`github` (Issue Bounties & TON Grants)** — 100% чистота. 4 сбалансированных запроса (без превышения unauth rate-limit) + репозиторий `ton-society/grants-and-bounties`.
3. **`tg_web` (10 прямых публичных TG-каналов)** — парсер `tg_web_fetcher.py` извлекает ВСЕ скрытые `<a href>` и inline-кнопки (чтобы блокировать скрытые Kwork/FL ссылки) + KZ WhatsApp (`wa.me/77...`) и телефоны (`+7 7xx`):
   * `web3hiring`, `freelancetaverna`, `vakansii_tehspecialists`, `program_job`, `kzfreelance`, `freeworkfeed`, `job_python`, `normrabota`, `remoteit`, `cryptojobslist`.
4. **`rss` (Прямые фиды и JSON-доски)** — `hn.algolia.com` (`SEEKING FREELANCER` с прямыми email/TG), `cryptojobslist.com/rss`, `weworkremotely.com`, `remoteok.com`, `remotive.com`.
5. **`telegram` (MTProto чаты)** — `itmankz`, `freelance_chat_it` и прямые каналы из `channels.json`.

---

## 2. v4: US USD-to-Card Verified Sources (Фиатные USD источники без W-2/Corporate Wall)

В версии **v4** радар поддерживает верифицированные JSON/RSS API и фиды с фиатными USD вакансиями, ориентированными на contractor/freelance формат с прямым зачислением на карты, Payoneer, Wise или международные счета без прохождения жестких корпоративных HR-фильтров США (W-2, US SSN, строгий локальный onsite).

**Список живых HTTP-200 US JSON/RSS источников:**
1. **`hn_algolia`** (`hn.algolia.com`) — архив Hacker News "Who's Hiring" / "Seeking Freelancer" с фильтрацией по USD рейт-картам.
2. **`remotive_api`** (`remotive.com/api/remote-jobs`) — проверенный JSON API удаленной работы с USD фиксом.
3. **`jobicy_api`** (`jobicy.com/api/v2/remote-jobs`) — глобальный агрегатор удаленных заказов.
4. **`remoteok_api`** (`remoteok.com/api`) — JSON-фид IT-вакансий с прямым контактом рекрутера.
5. **`himalayas_api`** (`himalayas.app/jobs/api`) — современный API удаленной работы с поддержкой contractor условий.
6. **`working_nomads`** (`workingnomads.com/jobs-api`) — API заказов для цифровых кочевников.
7. **`weworkremotely`** (`weworkremotely.com/remote-jobs.rss`) — классический RSS-фид WWR.
8. **`authentic_jobs`** (`authenticjobs.com/rss`) — фид цифровых вакансий и контрактов.
9. **`nodesk`** (`nodesk.net/feed.rss`) — RSS-агрегатор remote-only проектов.
10. **`jobspresso`** (`jobspresso.co/feed`) — фид tech-контрактов.
11. **`real_work_from_anywhere`** (`realworkfromanywhere.com/feed`) — глобальные вакансии без привязки к офису.
12. **`python_org`** (`python.org/jobs/feed/rss`) — официальный RSS вакансий Python Software Foundation.
13. **`golang_projects`** (`golangprojects.com/index.xml`) — специализированный фид Go-разработки.
14. **`four_day_week_api`** (`api.4dayweek.com/v1/remote-jobs`) — API компаний с гибким графиком и контрактной оплатой.
15. **`github_usd_issues`** — автоматический сбор GitHub-issues с метками `usd`, `fiat`, `contractor`, `wise`, `payoneer`.

**Как отсеиваются лишние посты в v4:**
* **Crypto-only фильтрация:** Посты, требующие исключительно неликвидные токены или скам-монеты без возможности получения фиата/USDC, автоматически понижаются в скоринге.
* **W-2 / US-only Strip:** Фильтры (`docs_and_kyc_shield.py`) жестко отсекают вакансии с требованиями `W-2`, `US citizen`, `Green Card`, `SSN required`, `must reside in US`, оставляя исключительно `1099`, `contractor`, `worldwide`, `remote global`, поддерживающие международный расчет на карты и счета.

---

## 3. 5 One-Click Пресетов (`source_presets.py`)

Ни один пресет по умолчанию **не содержит** FL.ru, Kwork, Freelancehunt или KYC-зеркал:

1. `--preset kz_kzt_focus` — прямые KZ/CIS TG-каналы (`kzfreelance`, `program_job`, `freelancetaverna`, `freeworkfeed`, `vakansii_tehspecialists`, `job_python`), приоритет KZT / Kaspi / Halyk / Freedom / Bereke.
2. `--preset crypto_bounty_hunter` — Superteam Earn + GitHub/Opire/TON баунти + `web3hiring` + `cryptojobslist`.
3. `--preset appsec_auditor` — AppSec, пентест и аудит смарт-контрактов на GitHub и Superteam.
4. `--preset python_bot_sniper` — Python, Telegram-боты, парсеры: прямые TG-каналы + HN Freelance + GitHub.
5. `--preset full_radar` — полный мультиконтурный радар по всем чистым источникам по умолчанию.

---

## 4. Защитные экраны (0-token Shield)

* **`docs_and_kyc_shield.py` (`STRICT_PLATFORM_WALL=1`):** 5-категорийный щит — блокирует KYC-биржи (`FL.ru`, `Kwork`, `Freelancehunt`, `Upwork`, `Fiverr`, `HH`, `Deel`, `Solar Staff`, `EasyStaff`, `Консоль.Про`, `СБР`, `Сейф`), юрлица/налоги (`ИП`, `ТОО`, `ООО`, `СЗ`, `НПД`, `Мой налог`, `УСН`, `ЕНПФ`, `ОСМС`, `ЭСФ`, `АВР`, `СНТ`, `БИН`), договоры/HR (`ГПХ`, `ТК РК/РФ`, `скан паспорта`, `удостоверение личности`, `проверка СБ`) и глобальный KYC/tax (`W-8BEN`, `1099-NEC`, `Stripe Connect KYC`).
* **`direct_contact_verifier.py`:** проверяет наличие прямого контакта вне площадок-посредников.
* **`non_dev_filter.py` & `order_heuristics.py`:** отсекают не-разработку и скрытые HR-вакансии.
* **`scam_guard.py` & `payment_policy.detect_bounty_trap`:** блокируют крипто-сигналы, дрейнеры, аренду аккаунтов, $1 prompt-injection баунти.

---

## 5. Исключённые / Заблокированные Источники (Purged)

* **`fl.ru` (RSS cat 5 & 2):** удалён — требует паспорт/СБР и платный PRO для откликов (0% чистоты).
* **`freelancehunt.com`:** удалён — верификация личности и Сейф (0% чистоты).
* **`it_zakazy`, `zablik_orders`, `workmasterit`, `theyseeku`, `job_developer`:** удалены — TG-зеркала со скрытыми inline-кнопками на `kwork.ru`, `fl.ru`, `intwork.top`, `finder.work` (0% чистоты).
* **`zakazy_it`, `freevacanciesit`, `cryptocurrencyjobs.co`:** удалены — paywall LeadRadar, HR-вакансии и требования ИП/договоров.

---

## 6. Полезные CLI-команды

```bash
# Аудит чистоты всех источников (проверка на скрытые KYC-ссылки)
python kyc_platform_audit.py --sources superteam,tg_web,github,rss,remotive_api,jobicy_api

# Живое сканирование + автономный HTML-отчёт
python live_radar_scan.py --sources superteam,tg_web,github,rss,remotive_api --use-llm --export-html scan.html

# Сканирование прямых KZ/CIS заказов
python live_radar_scan.py --preset kz_kzt_focus --use-llm

# 10-стадийный anti-ReDoS бенчмарк
python radar_benchmark.py --count 1000
```
