# tg-scout v2.5 — Мультиконтурный Автономный Радар Заказов

`tg-scout` — это профессиональный инструмент для автоматизированного поиска, фильтрации и отклика на IT-заказы, фриланс и крипто-баунти. Версия v2.5 объединяет 29 проверенных источников и мощный комплекс защиты от бюрократии и спама.

## 1. 29 Верифицированных Источников (Мультиконтурный Мониторинг)

Радар сканирует рынок в реальном времени через 6 направлений (всего 29 активных каналов и платформ):
1. **`superteam`**: Superteam Earn (Solana, TON, USDC, USDG, SOL).
2. **`github`**: Поиск по тегам Opire, Algora, `bounty` (включая `ton-society/grants-and-bounties`).
3. **`rss`**: Агрегаторы Freelancehunt, FL.ru, CryptoJobsList, WeWorkRemotely, RemoteOK, Remotive.
4. **`tg_web`**: 15 публичных TG-каналов (`it_zakazy`, `zablik_orders`, `workmasterit`, `theyseeku`, `normrabota`, `job_developer`, `program_job`, `remoteit`, `freelancetaverna`, `job_python`, `vakansii_tehspecialists`, `freeworkfeed`, `cryptojobslist`, `web3hiring`, `kzfreelance`).
5. **`telegram`**: MTProto-мониторинг закрытых IT/KZ чатов (`itmankz`, `freelance_chat_it`).
6. **`reddit`**: Профильные сабреддиты (`forhire`, `slavelabour`, `DoneDirtCheap`, `Jobs4Bitcoins`, `freelance_forhire`).

## 2. Платежный Движок (Crypto + KZT без KYC)

Радар настроен на мгновенные выплаты без лишних формальностей:
* **Криптовалюта (No KYC):** USDT, USDC, USDG, TON, SOL, BTC, ETH — прямые переводы на кошелек.
* **Казахстанский контур (KZT / ₸):** Прямые переводы на Kaspi Gold, Halyk, Freedom, Forte, Jusan, Bereke.
* **Жесткий стоп-лист:** Автоматически блокируются любые упоминания `ИП`, `ТОО`, `ООО`, `самозанятость`, `БИН`, `ЭСФ`, `АВР`, `ГПХ`, `ТК РК` / `ТК РФ`, `безнал`, `НДС`, `KYC`, `HR` (`NO_LEGAL_DOCS_ONLY=1`).

## 3. 4-Уровневая 0-Token Защита

Многоуровневый фильтр отсекает мусор до обращения к LLM:
1. **`payment_policy`**: Блокировка юридической бюрократии и требующих KYC.
2. **`order_heuristics`**: Отсев замаскированных вакансий HR и кадровых агентств.
3. **`non_dev_filter`**: Фильтрация не-технических задач (SMM, видеомонтаж, копирайтинг, продажи).
4. **`scam_guard`**: Защита от скама, предоплат, крипто-драйнеров и сомнительных схем.

## 4. Продвинутые Модули и Команды

- `/pitch` (`proposal_generator`) — генерация персональных предложений и откликов под заказ.
- `/watch`, `/watchlist`, `/unwatch` (`watchlist_matcher`) — отслеживание стека и технологий по ключевым словам.
- `/digest`, `--digest-md` (`digest_builder`) — формирование и экспорт дайджестов лучших лидов в Markdown.
- `/analytics` (`analytics_engine`) — глубокая статистика и аналитика по воронке лидов.
- `lead_crm` — встроенная CRM для управления статусами лидов (`new`, `applied`, `skipped`).
- `/presets`, `--preset` (`source_presets`) — быстрое переключение профилей источников.
- `alert_router` — отправка алертов в Discord, Slack, ntfy или произвольный Webhook.
- **Web UI:** Локальная панель управления без внешних зависимостей (`python web_dashboard.py --db leads.db --port 8787`).

## 5. CLI и Верификация

Инструменты разработки и тестирования:
```bash
# Запуск сканирования
python live_radar_scan.py --sources superteam,tg_web,github,rss --use-llm

# Аудит качества источников
python audit_sources.py --json-out audit_report.json

# Бенчмарк работы радара
python radar_benchmark.py --json-out benchmark_report.json

# Запуск тестов
pytest -q
```
