"""Red-team pytest suite for tricky Telegram t.me/s/ HTML edge cases."""

from __future__ import annotations

import pytest

from direct_contact_verifier import verify_direct_contact
from docs_and_kyc_shield import inspect_docs_and_kyc
from tg_web_fetcher import parse_tg_web_html


def _wrap_post(channel: str, post_id: int, body_html: str, extra_html: str = "") -> str:
    return (
        f'<div class="tgme_widget_message_wrap">'
        f'  <div class="tgme_widget_message" data-post="{channel}/{post_id}">'
        f'    <div class="tgme_widget_message_text">{body_html}</div>'
        f'    {extra_html}'
        f'    <a class="tgme_widget_message_date" href="https://t.me/{channel}/{post_id}">'
        f'      <time datetime="2026-12-28T12:00:00+00:00"></time>'
        f'    </a>'
        f'  </div>'
        f'</div>'
    )


@pytest.mark.parametrize(
    "hidden_url",
    [
        "https://kwork.ru/projects/991234?utm_source=tg&amp;ref=1",
        "https://www.fl.ru/projects/5412300/python-bot.html",
        "https://freelancehunt.com/project/telegram-bot/123456.html",
        "https://intwork.top/order/778899",
        "https://finder.work/vacancies/5511",
    ],
)
def test_inline_button_hiding_kyc_platform_is_extracted_and_blocked(hidden_url: str) -> None:
    btn = f'<div class="tgme_widget_message_inline_keyboard"><a class="tgme_widget_message_inline_button" href="{hidden_url}">Откликнуться</a></div>'
    html_doc = _wrap_post(
        "clean_looking_mirror",
        10,
        "Нужен Python разработчик для создания Telegram бота, бюджет 50000 руб.",
        extra_html=btn,
    )
    items = parse_tg_web_html(html_doc, channel="clean_looking_mirror")
    assert len(items) == 1
    item = items[0]
    outbound = [t[4:] for t in item.tags if t.startswith("url:")]
    assert len(outbound) >= 1
    verdict = inspect_docs_and_kyc(
        item.text,
        title=item.title,
        url=item.url,
        contact=item.contact,
        outbound_urls=outbound,
        source_key=item.source_key,
        strict_platform_wall=True,
    )
    assert verdict.blocked is True
    assert verdict.category == "platform_kyc_wall"


@pytest.mark.parametrize(
    "contact_snippet",
    [
        "Писать в WhatsApp: https://wa.me/77051234567",
        "Телефон для связи в Алматы: +7 (701) 234-56-78",
        "Звоните или пишите +77071234567",
        "Контакт в KZ: 8 747 555 44 33",
    ],
)
def test_kz_whatsapp_and_phone_formats_extracted_and_verified(contact_snippet: str) -> None:
    html_doc = _wrap_post(
        "kzfreelance",
        42,
        f"Нужен разработчик Python/FastAPI для парсера. Оплата на Kaspi Gold 150 000 тенге, без ИП. {contact_snippet}",
    )
    items = parse_tg_web_html(html_doc, channel="kzfreelance")
    assert len(items) == 1
    item = items[0]
    assert item.contact and item.contact != "не указан"
    verdict = inspect_docs_and_kyc(
        item.text,
        url=item.url,
        contact=item.contact,
        source_key=item.source_key,
    )
    assert verdict.blocked is False
    report = verify_direct_contact(
        item.text,
        url=item.url,
        contact=item.contact,
        source_type="tg_web",
        source_key=item.source_key,
    )
    assert report.has_direct_contact is True


def test_channel_self_links_and_direct_handle_pass_cleanly() -> None:
    html_doc = _wrap_post(
        "program_job",
        777,
        'Ищу Python разработчика на Telegram бота (aiogram 3). Бюджет 300 USDT TRC20, без ИП и договора. '
        'Пишите <a href="https://t.me/direct_buyer_dev">@direct_buyer_dev</a>. '
        'Канал <a href="https://t.me/program_job">@program_job</a>.',
    )
    items = parse_tg_web_html(html_doc, channel="program_job")
    assert len(items) == 1
    item = items[0]
    outbound = [t[4:] for t in item.tags if t.startswith("url:")]
    verdict = inspect_docs_and_kyc(
        item.text,
        url=item.url,
        contact=item.contact,
        outbound_urls=outbound,
        source_key=item.source_key,
    )
    assert verdict.blocked is False
    assert verdict.is_verified_no_docs is True
    report = verify_direct_contact(
        item.text,
        url=item.url,
        contact=item.contact,
        source_type="tg_web",
        source_key=item.source_key,
    )
    assert report.has_direct_contact is True
    assert "@direct_buyer_dev" in report.best_contact


@pytest.mark.parametrize("raw_html", ["", "   ", "<html><body>no messages</body></html>", "<<<broken>>>"])
def test_empty_or_corrupt_html_returns_empty_list(raw_html: str) -> None:
    assert parse_tg_web_html(raw_html, channel="any_channel") == []
