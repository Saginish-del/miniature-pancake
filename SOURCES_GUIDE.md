# Руководство по источникам и фильтрам tg-scout radar

В данном руководстве описаны принципы работы проверенной линии из 29 живых источников заказов, пресеты быстрого запуска, защитные экраны (`non_dev_filter`, `scam_guard`), антибюрократические фильтры, а также консольные инструменты.

---

## 1. Проверенная линейка из 29 живых источников (Tier-1 & Live Lineup)

1. **`superteam` (Superteam Earn)**
   * **Назначение:** Агрегатор крипто-баунти и Web3 экосистем (Solana, TON) с оплатой в USDC, SOL.
2. **`github` (Issue Bounties & Escrow)**
   * **Назначение:** Поиск задач через `opire.dev`, `algora.io` и репозитории с тегами `bounty`, `reward` (TON, Solana, Python, Go). Высокий приоритет: Escrowed USDC баунти получают рейтинг 95/100.
3. **`rss` (Агрегаторы RSS/JSON)**
   * **Назначение:** Парсинг проверенных фидов (Freelancehunt, FL.ru, CryptoJobsList, WeWorkRemotely, RemoteOK, Remotive).
4. **`tg_web` (Веб-скрейпер `t.me/s/`)**
   * **Назначение:** 15 публичных Telegram-каналов (`it_zakazy`, `zablik_orders`, `workmasterit`, `theyseeku`, `normrabota`, `job_developer`, `program_job`, `remoteit`, `freelancetaverna`, `job_python`, `vakansii_tehspecialists`, `freeworkfeed`, `cryptojobslist`, `web3hiring`, `kzfreelance`).
5. **`telegram` (MTProto / Чат-скаут)**
   * **Назначение:** Мониторинг закрытых и публичных KZ/IT чатов (`itmankz`, `freelance_chat_it`) в реальном времени.

---

## 2. 5 One-Click Пресетов конфигурации

Для быстрого переключения профилей поиска используйте флаг `--preset`:
1. `--preset kz_kzt_focus` — фокус на рынок Казнета, оплату в тенге (Kaspi, Halyk) и локальные IT-чаты.
2. `--preset crypto_bounty_hunter` — охота за крипто-баунти (Superteam, GitHub/Opire/Algora) в USDC/USDT/SOL/TON.
3. `--preset appsec_auditor` — поиск задач по аудиту безопасности, смарт-контрактам и бэкенду.
4. `--preset python_bot_sniper` — снайперский поиск Python-разработки, телеграм-ботов и парсеров.
5. `--preset full_radar` — максимальный комплексный сканер по всем 29 источникам.

---

## 3. Защитные экраны (0-token Shield) и Анти-ИП фильтр

* **`non_dev_filter`:** Отсекает непрофильные не-разработческие задачи (копирайтинг, дизайн без кода, SMM) без траты токенов LLM.
* **`scam_guard`:** Блокирует подозрительные офферы, скам-предложения и схемы с предоплатой курсов/материалов.
* **Анти-ИП / Анти-Документы (`NO_LEGAL_DOCS_ONLY=1`):** Блокирует бюрократию (ИП, ТОО, ТК РК/РФ, ГПХ, ЭСФ, АВР, W-2, KYC).

---

## 4. Отсеянные / Заблокированные Источники (Pruned)

* **`cryptocurrencyjobs.co`:** Удален из-за нулевой полезности (0-clean corporate HR) — сплошной поток рекрутерского спама и корпоративных вакансий с наймом в штат.
* **`zakazy_it` (TG Web):** Отключен из-за paywall LeadRadar и блокировки контента.
* **`freevacanciesit`:** Отсеян из-за жестких требований юридических лиц и договоров (legal-docs).

---

## 5. Быстрый старт и CLI команды

1. **Живое сканирование с пресетом:**
   ```bash
   python live_radar_scan.py --preset crypto_bounty_hunter --use-llm
   ```
2. **Запуск Веб-панели управления:**
   ```bash
   python web_dashboard.py --port 4000
   ```
3. **Аудит источников и таблица здоровья (Leaderboard):**
   ```bash
   python audit_sources.py --sources superteam,tg_web,github,rss --json-out audit_report.json
   ```
4. **Комплексный бенчмарк радара:**
   ```bash
   python radar_benchmark.py --json-out benchmark_report.json
   ```
