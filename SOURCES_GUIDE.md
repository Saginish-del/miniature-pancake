# Руководство по источникам и фильтрам tg-scout radar

В данном руководстве описаны принципы работы проверенных источников заказов, приоритеты систем оплаты, жесткая фильтрация бюрократии, а также консольные инструменты для сканирования и аудита.

---

## 1. Проверенные Живые Источники Заказов (Tier-1)

1. **`superteam` (Superteam Earn)**
   * **Назначение:** Агрегатор крипто-баунти и проектов экосистем Solana, TON и Web3 с оплатой в USDC, USDG, SOL за разработку, дизайн и контент.

2. **`github` (Issue Bounties)**
   * **Назначение:** Поиск открытых задач в репозиториях по тегам Algora, Opire, `bounty`, `reward` с акцентом на TON, Solana, Python, Go, Android.

3. **`rss` (Агрегаторы RSS/JSON)**
   * **Назначение:** Парсинг лент Freelancehunt, FL.ru, CryptoJobsList, WeWorkRemotely, RemoteOK и Remotive.

4. **`tg_web` (Веб-скрейпер `t.me/s/`)**
   * **Назначение:** 15 публичных Telegram-каналов (`it_zakazy`, `zablik_orders`, `workmasterit`, `theyseeku`, `normrabota`, `job_developer`, `program_job`, `remoteit`, `freelancetaverna`, `job_python`, `vakansii_tehspecialists`, `freeworkfeed`, `cryptojobslist`, `web3hiring`, `kzfreelance`).

5. **`telegram` (MTProto)**
   * **Назначение:** Чтение закрытых и публичных KZ/IT чатов в реальном времени (`itmankz`, `freelance_chat_it`).

---

## 2. Приоритеты Оплаты

Радар нацелен на поиск заказов с наиболее ликвидными способами расчета:
* **Криптовалюта (Crypto):** USDT, USDC, USDG, TON, BTC, SOL, ETH (прямые переводы на кошелек за выполнение тасков без KYC).
* **Казнет и Тенге (KZT / ₸):** Kaspi Gold, Halyk, Freedom, Forte, Jusan (прямой перевод на карту физлица).

---

## 3. Жесткий Анти-ИП / Анти-Документы фильтр (`NO_LEGAL_DOCS_ONLY=1`)

Система мгновенно блокирует (0 токенов) бюрократические и HR-предложения:
* **Стоп-слова:** `ИП`, `ТОО`, `ООО`, `самозанятость`, `БИН`, `ЭСФ`, `АВР`, `ГПХ`, `ТК РК` / `ТК РФ`, `безнал на р/с`, `акты`, `НДС`, `W-2`, `1099`, `LLC`, `KYC`, `HR`.
* **Исключение:** Если указано `без ИП`, `без договора` или `no KYC`, лид пропускается.

---

## 4. Отсеянные / Заблокированные Источники (Pruned)

* **`zakazy_it` (TG Web):** Отключен из-за LeadRadar paywall и блокировки контента.
* **`cryptodevjobs`:** Удален из-за большого объема HR-шума и рекрутерской спам-рассылки.
* **`freevacanciesit`:** Отсеян из-за жестких требований юрлиц и договоров (legal-docs).
* **`superteam:project`:** Заблокирован/удален из-за 0 полезных элементов в выдаче (выдавал пустые листинги).

---

## 5. Быстрый старт и CLI команды

Для работы с радаром используйте готовые команды:

1. **Запуск живого сканирования:**
   ```bash
   python live_radar_scan.py --sources superteam,tg_web,github,rss --use-llm
   ```

2. **Аудит источников и построение таблицы здоровья (Leaderboard):**
   ```bash
   python audit_sources.py --sources superteam,tg_web,github,rss,reddit --json-out audit_report.json
   ```

3. **Запуск комплексного бенчмарка радара:**
   ```bash
   python radar_benchmark.py --json-out benchmark_report.json
   ```
