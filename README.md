# tg-scout v5 — Direct-Client 20-Agent AI-Swarm Radar (USD → карта KZ, 0 бирж)

`tg-scout` v5 сфокусирован на **прямых заказах от фаундеров и агентств (0 фриланс-бирж, 0 PayPal-only, 0 вакансий в штат, 0 крипты)** в нишах, где 1 оркестратор + до 20 параллельных кодинг-агентов с изолированным контекстом (`tools/swarm/swarm.py`) выполняют заказы в **10–20× быстрее** одиночки:
- 🤖 **AI-агенты & автоматизация** (`n8n`, `Make.com`, Voice AI / Vapi / Retell, RAG, Playwright + Docker микросервисы)
- 🚀 **Full-Stack SaaS MVP и дашборды** (`Next.js`, `React`, `TypeScript`, `FastAPI`, `Supabase`, `WeWeb/Xano`, `Frappe/ERPNext`)
- 🔌 **Плагины, расширения и API-интеграции** (`Discourse`, `Shopify`, Chrome Extensions, webhooks, CRM/ERP sync)
- 🧊 **3D / WebGL веб-приложения и конфигураторы** (`Three.js`, `Babylon.js`, `PlayCanvas`)
- 🛠 **Парсеры/ETL, рефакторинг/QA и CLI/MCP/JUCE**

### Быстрый старт (v5 Direct AI-Swarm → карта KZ)
```bash
# Живой скан 15 прямых Discourse-досок + HN SEEKING FREELANCER + GitHub USD (0 бирж, 0 PayPal-only)
python live_radar_scan.py --us-swarm-direct --limit 15 --export-us-html /tmp/us_swarm_orders.html
# Или напрямую через пайплайн (по умолчанию включён direct_swarm_mode=True):
python us_pipeline_runner.py --limit 15 --min-score 45 --export-html /tmp/us_swarm_orders.html
```

### Ключевые модули v5
- **`us_discourse_orders_fetcher.py` + `us_direct_sources_catalog.json`**: 15 верифицированных публичных Discourse-сообществ (`n8n`, `Make.com`, `Meta Discourse`, `Three.js`, `Babylon.js`, `WeWeb`, `Frappe`, `Shopify`, `Activepieces`, `Latenode`, `PlayCanvas`, `Roots`, `JUCE`, `Anvil`, `Hugo`) с авто-подгрузкой OP-постов и жёсткой очисткой от саморекламы (`[For Hire]`, `Platinum Partner`, `Free diagnosis`).
- **`us_kz_card_payout_guard.py`**: жёсткий щит выплат на карту КЗ — блокирует все 14 фриланс-бирж (`Upwork`, `Fiverr`, `Freelancer.com`, `Toptal`, `FL.ru`, `Kwork`, `Contra` и др.), `PayPal only` (включая `DataAnnotation` / `Outlier`), `Venmo/Zelle/CashApp/US ACH only` и `Stripe Connect only`; пропускает мульти-рельсы (`PayPal or Wise`) и прямых клиентов (рекомендует `Paysend` до \$400, `Wise` \$400–\$3,000, `SWIFT Wire` от \$3,000).
- **`ai_swarm_niche_scorer.py`**: оценивает каждый заказ под рой из 4–20 параллельных агентов (`S_SWARM_KILLER` / `A_STRONG_FIT`), жёстко режет не-роевые задачи (логотипы, 2D-анимация, монтаж видео, озвучка, холодные звонки, поддержка, копирайтинг) и фулл-тайм вакансии (`us_freelance_gig_filter.py`).
- **`ai_swarm_execution_blueprint.py`**: генерирует 3-волновой план на 4–20 агентов (готовый JSON для `swarm.py`), расчёт чистых USD/KZT на карту КЗ и готовый питч/DM клиенту на нативном английском без бирж и PayPal.
- **Пресет:** `us_ai_swarm_direct` (а также `us_usd_card_hunter`, `us_startup_contracts`, `us_high_ticket_dev`).
- **Команды Telegram-бота v5:** `/swarmscan [limit]`, `/blueprint <lead_id>`, `/usmode [on|off]`, `/usscan`, `/uscalc <usd>`, `/uspayouts`, `/uspitch <lead_id>`.
- **Web Dashboard API:** `GET /api/us/swarm-leads`, `GET /api/us/blueprint/<lead_id>`, `GET /api/us/leads`, `GET /api/us/payout-calc`, `GET /api/us/payouts`, `GET /api/us/pitch/<id>`, `GET /api/us/sources`.
- **18-стадийный anti-ReDoS бенчмарк:** `python radar_benchmark.py --count 1000` (все 18 стадий < 50 мс).

---

## Предыдущий контур v3 (Zero Docs / Zero KYC / Crypto & KZT)

`tg-scout` v3 также сохраняет контур поиска IT-заказов с **прямой оплатой в крипте (No-KYC)** или **тенге (KZT / Kaspi / Halyk / Freedom / Forte / Jusan / Bereke)** и **прямыми контактами заказчиков**.

В версии **v3** полностью вырезаны биржи с паспортом/СБР/KYC-стенами (`FL.ru`, `Kwork`, `Freelancehunt`, `Upwork`, `Fiverr`, `HH.ru/kz`, `Deel`, `Solar Staff`, `EasyStaff`, `Консоль.Про`) и TG-каналы-зеркала со скрытыми кнопками на эти биржи (`it_zakazy`, `zablik_orders`, `workmasterit`, `theyseeku`, `job_developer`).

---

## 1. Верифицированные Источники (Zero-Platform-Wall Lineup)

Все источники по умолчанию прошли живой аудит чистоты (`kyc_platform_audit.py` — **0 источников `PURGE_KYC_WALL`**, **0 `PURGE_DOCS_HEAVY`**):

1. **`superteam`**: Superteam Earn (`bounty`) — 100% крипто-баунти без KYC (USDC, USDG, SOL).
2. **`github`**: 4 целевых Search API запроса (Opire / Escrowed / Python / Go / Android / TON / Solana) + `ton-society/grants-and-bounties` — 100% прямые PR/кошелёк баунти.
3. **`tg_web`**: 10 прямых публичных Telegram-каналов с извлечением скрытых `<a href>` / inline-кнопок и KZ-контактов (`@username`, `wa.me/77...`, `+7 7xx`): `web3hiring`, `kzfreelance`, `program_job`, `freelancetaverna`, `vakansii_tehspecialists`, `freeworkfeed`, `job_python`, `normrabota`, `remoteit`, `cryptojobslist`.
4. **`rss`**: Hacker News Algolia `SEEKING FREELANCER` (`hn_freelance_fetcher.py`, прямые email/TG контакты), `CryptoJobsList`, `WeWorkRemotely`, `RemoteOK`, `Remotive`.
5. **`telegram`**: MTProto-мониторинг IT/KZ чатов (`itmankz`, `freelance_chat_it` и др.).
6. **`reddit`**: Сабреддиты (`forhire`, `slavelabour`, `DoneDirtCheap`, `Jobs4Bitcoins`, `freelance_forhire`).

---

## 2. 5-Категорийный Щит Anti-Documents & Anti-KYC v3 (`docs_and_kyc_shield.py`)

Работает на **0 токенах LLM** во всех контурах (`llm_filter.prefilter_post`, `live_radar_scan`, `scout_service`, `mtproto_scout`, `scoring`, `web_dashboard`) + дублируется в системном промпте LLM:

1. **`platform_kyc_wall`** (`STRICT_PLATFORM_WALL=1`): блокирует `FL.ru`, `Kwork`, `Freelancehunt`, `Freelance.ru`, `Habr Freelance`, `Upwork`, `Fiverr`, `Toptal`, `HH.ru/HH.kz`, `Deel`, `Solar Staff`, `EasyStaff`, `Консоль.Про`, `Jump.Finance`, `intwork.top`, `finder.work`, `jobss.ru`, `leadradar`, а также текстовые ловушки **СБР / Сейф / Безопасная сделка** (включая ссылки, спрятанные в Telegram inline-кнопках).
2. **`legal_entity_or_tax_docs`**: `ИП`, `ТОО`, `ООО`, `ФОП`, `ФЛП`, `самозанятость`, `СЗ`, `НПД`, `Мой налог`, `УСН`, `ЕНПФ`, `ОСМС`, `БИН`, `ИИН`, `ИНН`, `ЭСФ`, `АВР`, `ЭАВР`, `СНТ`, `УПД`, `ЭДО`, `Диадок`, `СБИС`, `безнал на р/с`, `выставить счёт`, `закрывающие документы`, `НДС`, `госзакупки`, `Самрук-Казына`.
3. **`contract_or_hr_docs`**: `договор ГПХ/подряда`, `ТК РК/РФ`, `скан паспорта`, `удостоверение личности`, `проверка СБ`, `трудовая книжка`, `в штат`.
4. **`global_kyc_tax_docs`**: `KYC`, `KYB`, `AML`, `ID/passport verification`, `W-2`, `W-9`, `W-8BEN`, `1099`, `Stripe Connect KYC`, `Payoneer KYC`, `VAT/tax invoice`, `LLC required`, `MSA`, `SOW`.
5. **`verified_no_docs`** (скоринг 100): явные отрицания (`без ИП`, `без договора`, `без СБР`, `не через kwork`, `no KYC`) не блокируются и получают бейдж `✅ Без доков`.

---

## 3. Платежные Рельсы и Верификация Контактов

- **`payment_rails_classifier.py`**: классифицирует рельсы выплат (`direct_crypto_nokyc`, `direct_kzt_kaspi`, `direct_cis_p2p`, `direct_global_freelance`, `platform_escrow_kyc`, `legal_invoice_b2b`).
- **`direct_contact_verifier.py`**: проверяет наличие реального прямого контакта (`@telegram`, `wa.me/77...`, `+7 7xx`, email, GitHub PR, Superteam wallet) вне бирж-посредников.
- **`client_quality_scorer.py`**: единый скоринг качества заказа с жёстким обнулением за KYC-стены и доки.
- **`bounty_claim_tracker.py`**: SQLite-трекер активных no-KYC крипто/GitHub/Superteam/TON баунти-клеймов и выплат.
- **`batch_report_exporter.py`**: автономный dark-mode HTML-отчёт с фильтрацией и кнопкой копирования питча (`--export-html`).

---

## 4. Команды Telegram-бота v3 и Web Dashboard v2

- **Telegram-бот (`tg_bot.py`):**
  - `/strictdocs [on|off]` — переключение щита от KYC-бирж (`FL.ru`, `Kwork`, `Upwork`, `Deel`, `СБР`).
  - `/nodocs [on|off]` — переключение фильтра от ИП/ТОО/договоров/ЭСФ/KYC.
  - `/crm` — воронка сделок из `lead_crm.py`.
  - `/bounties` — активные no-KYC баунти и сводка выплат из `bounty_claim_tracker.py`.
  - `/pitch <id>`, `/watch`, `/watchlist`, `/unwatch`, `/analytics`, `/presets`, `/digest`, `/search`, `/health`, `/scan`.
- **Web Dashboard v2 (`web_dashboard.py`):**
  - `GET /api/leads` — с бейджами `docs_badge`, `payment_rail_badge`, `has_direct_contact`, `kz_badge`, `budget_badge`.
  - `GET /api/crm`, `POST /api/leads/<id>/crm` — управление воронкой сделок.
  - `GET /api/watchlist`, `POST /api/watchlist` — правила мониторинга.
  - `GET /api/bounties` — трекер крипто-баунти.

---

## 5. Быстрый старт и CLI

```bash
# Живой мульти-источниковый скан с LLM и автономным HTML-отчётом
python live_radar_scan.py --sources superteam,tg_web,github,rss --use-llm --export-html report.html

# Прямые KZ/CIS заказы (KZT / Kaspi / без FL и Kwork)
python live_radar_scan.py --preset kz_kzt_focus --use-llm

# Аудит чистоты всех источников (No-Docs & No-KYC Purity Leaderboard)
python kyc_platform_audit.py --sources superteam,tg_web,github,rss

# Поиск новых прямых TG-каналов без KYC-стен
python tg_channel_hunter.py --channels kzfreelance,program_job

# 10-стадийный бенчмарк скорости и anti-ReDoS (< 50 мс)
python radar_benchmark.py --count 1000

# Локальный Web Dashboard v2
python web_dashboard.py --db leads.db --port 8787

# Полный прогон тестов
pytest -q
```
