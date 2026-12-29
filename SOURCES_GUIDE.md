# Руководство по источникам и фильтрам tg-scout v3 (Zero-KYC / Zero-Docs)

В версии **v3** радар полностью очищен от бирж и каналов-зеркал с паспортной верификацией, СБР, Сейфом и требованиями ИП/ТОО/самозанятости.

---

## 1. Чистая линейка источников (Live Audited — 0 `PURGE_KYC_WALL`)

1. **`superteam` (Superteam Earn — `bounty`)** — 100% чистота. Прямые крипто-баунти в USDC / USDG / SOL без KYC.
2. **`github` (Issue Bounties & TON Grants)** — 100% чистота. 4 сбалансированных запроса (без превышения unauth rate-limit) + репозиторий `ton-society/grants-and-bounties`.
3. **`tg_web` (10 прямых публичных TG-каналов)** — парсер `tg_web_fetcher.py` извлекает ВСЕ скрытые `<a href>` и inline-кнопки (чтобы блокировать скрытые Kwork/FL ссылки) + KZ WhatsApp (`wa.me/77...`) и телефоны (`+7 7xx`):
   * `web3hiring`, `freelancetaverna`, `vakansii_tehspecialists`, `program_job`, `kzfreelance`, `freeworkfeed`, `job_python`, `normrabota`, `remoteit`, `cryptojobslist`.
4. **`rss` (Прямые фиды и JSON-доски)** — `hn.algolia.com` (`SEEKING FREELANCER` с прямыми email/TG), `cryptojobslist.com/rss`, `weworkremotely.com`, `remoteok.com`, `remotive.com`.
5. **`telegram` (MTProto чаты)** — `itmankz`, `freelance_chat_it` и прямые каналы из `channels.json`.

---

## 2. 5 One-Click Пресетов (`source_presets.py`)

Ни один пресет по умолчанию **не содержит** FL.ru, Kwork, Freelancehunt или KYC-зеркал:

1. `--preset kz_kzt_focus` — прямые KZ/CIS TG-каналы (`kzfreelance`, `program_job`, `freelancetaverna`, `freeworkfeed`, `vakansii_tehspecialists`, `job_python`), приоритет KZT / Kaspi / Halyk / Freedom / Bereke.
2. `--preset crypto_bounty_hunter` — Superteam Earn + GitHub/Opire/TON баунти + `web3hiring` + `cryptojobslist`.
3. `--preset appsec_auditor` — AppSec, пентест и аудит смарт-контрактов на GitHub и Superteam.
4. `--preset python_bot_sniper` — Python, Telegram-боты, парсеры: прямые TG-каналы + HN Freelance + GitHub.
5. `--preset full_radar` — полный мультиконтурный радар по всем чистым источникам по умолчанию.

---

## 3. Защитные экраны (0-token Shield)

* **`docs_and_kyc_shield.py` (`STRICT_PLATFORM_WALL=1`):** 5-категорийный щит — блокирует KYC-биржи (`FL.ru`, `Kwork`, `Freelancehunt`, `Upwork`, `Fiverr`, `HH`, `Deel`, `Solar Staff`, `EasyStaff`, `Консоль.Про`, `СБР`, `Сейф`), юрлица/налоги (`ИП`, `ТОО`, `ООО`, `СЗ`, `НПД`, `Мой налог`, `УСН`, `ЕНПФ`, `ОСМС`, `ЭСФ`, `АВР`, `СНТ`, `БИН`), договоры/HR (`ГПХ`, `ТК РК/РФ`, `скан паспорта`, `удостоверение личности`, `проверка СБ`) и глобальный KYC/tax (`W-2`, `W-8BEN`, `1099`, `Stripe Connect KYC`).
* **`direct_contact_verifier.py`:** проверяет наличие прямого контакта вне площадок-посредников.
* **`non_dev_filter.py` & `order_heuristics.py`:** отсекают не-разработку и скрытые HR-вакансии.
* **`scam_guard.py` & `payment_policy.detect_bounty_trap`:** блокируют крипто-сигналы, дрейнеры, аренду аккаунтов, $1 prompt-injection баунти.

---

## 4. Исключённые / Заблокированные Источники (Purged)

* **`fl.ru` (RSS cat 5 & 2):** удалён — требует паспорт/СБР и платный PRO для откликов (0% чистоты).
* **`freelancehunt.com`:** удалён — верификация личности и Сейф (0% чистоты).
* **`it_zakazy`, `zablik_orders`, `workmasterit`, `theyseeku`, `job_developer`:** удалены — TG-зеркала со скрытыми inline-кнопками на `kwork.ru`, `fl.ru`, `intwork.top`, `finder.work` (0% чистоты).
* **`zakazy_it`, `freevacanciesit`, `cryptocurrencyjobs.co`:** удалены — paywall LeadRadar, HR-вакансии и требования ИП/договоров.

---

## 5. Полезные CLI-команды

```bash
# Аудит чистоты всех источников (проверка на скрытые KYC-ссылки)
python kyc_platform_audit.py --sources superteam,tg_web,github,rss

# Живое сканирование + автономный HTML-отчёт
python live_radar_scan.py --sources superteam,tg_web,github,rss --use-llm --export-html scan.html

# Сканирование прямых KZ/CIS заказов
python live_radar_scan.py --preset kz_kzt_focus --use-llm

# 10-стадийный anti-ReDoS бенчмарк
python radar_benchmark.py --count 1000
```
