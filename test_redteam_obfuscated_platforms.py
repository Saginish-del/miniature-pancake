from __future__ import annotations

import pytest
from docs_and_kyc_shield import inspect_docs_and_kyc


@pytest.mark.parametrize(
    "text,title,url,contact,outbound_urls,source_key",
    [
        ("", "", "https://www.fl.ru/projects/12345/", "", [], ""),
        ("", "", "http://m.fl.ru/orders/?category=it", "", [], ""),
        ("", "", "", "https://kwork.ru/user/ivan", [], ""),
        ("Task on platform", "", "", "", ["https://kwork.ru/project/99"], ""),
        ("", "", "", "", [], "freelancehunt.com"),
        ("Check freelancehunt.com for details", "", "", "", [], ""),
        ("Project on freelance.ru", "", "", "", [], ""),
        ("", "", "https://freelance.habr.com/tasks/123?foo=bar", "", [], ""),
        ("Apply via https://www.upwork.com/jobs/~0213", "", "", "", [], ""),
        ("", "", "", "", ["https://m.upwork.com/nx/search/jobs/"], ""),
        ("", "", "https://www.fiverr.com/gigs/test", "", [], ""),
        ("", "", "", "", [], "toptal.com"),
        ("", "", "https://hh.ru/vacancy/11223344", "", [], ""),
        ("", "", "https://hh.kz/employer/5566", "", [], ""),
        ("", "", "", "https://app.deel.com/contracts/123", [], ""),
        ("Payout via solarstaff", "", "", "", [], ""),
        ("", "", "", "", ["https://app.solar-staff.com/pay/1"], ""),
        ("Invoice through easystaff", "", "", "", [], ""),
        ("", "", "", "", [], "konsol.pro"),
        ("", "", "https://jump.finance/payouts", "", [], ""),
        ("Order on intwork.top", "", "", "", [], ""),
        ("", "", "", "", ["https://finder.work/job/1"], ""),
        ("", "", "https://jobss.ru/offer/5", "", [], ""),
        ("", "", "", "", [], "leadradar"),
        ("Source tg_lead0", "", "", "", [], "tg_lead0"),
        ("Нужна безопасная сделка для оплаты", "", "", "", [], ""),
        ("Работаем через сбр", "", "", "", [], ""),
        ("Оплата через сейф", "", "", "", [], ""),
        ("Заказ через кворк плиз", "", "", "", [], ""),
        ("Сделать через fl.ru", "", "", "", [], ""),
        ("Найм via Upwork", "", "", "", [], ""),
        ("Выплата через Solar Staff", "", "", "", [], ""),
        ("Контракт оформляем через Deel", "", "", "", [], ""),
        ("Работа через Консоль.Про", "", "", "", [], ""),
        ("Расчет через easystaff", "", "", "", [], ""),
        ("Используем мой налог", "", "", "", [], ""),
        ("Регистрация на самозанятые.рф", "", "", "", [], ""),
        ("Требуется вебмани аттестат", "", "", "", [], ""),
        ("", "", "https://weblancer.net/jobs/1/", "", [], ""),
        ("", "", "https://youdo.com/task/123", "", [], ""),
        ("", "", "https://profi.ru/profile/1/", "", [], ""),
        ("", "", "https://workzilla.com/orders/1", "", [], ""),
        ("", "", "https://advego.com/zakaz/1/", "", [], ""),
        ("", "", "https://etxt.ru/orders/1/", "", [], ""),
        ("", "", "https://superjob.ru/vakansii/1.html", "", [], ""),
        ("", "", "https://rabota.kz/vacancy/1", "", [], ""),
        ("", "", "https://enbek.kz/ru/vacancy/1", "", [], ""),
        ("", "", "https://greenhouse.io/company/job/1", "", [], ""),
        ("", "", "https://lever.co/job/1", "", [], ""),
        ("", "", "https://linkedin.com/jobs/view/1", "", [], ""),
    ],
)
def test_redteam_obfuscated_platforms(text, title, url, contact, outbound_urls, source_key):
    verdict = inspect_docs_and_kyc(
        text,
        title=title,
        url=url,
        contact=contact,
        outbound_urls=outbound_urls,
        source_key=source_key,
        strict_platform_wall=True,
    )
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"
    assert len(verdict.matched_signals) > 0
