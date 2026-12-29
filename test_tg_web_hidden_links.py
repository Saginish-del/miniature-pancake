"""Tests for hidden outbound link and KZ contact extraction in tg_web_fetcher.

Verifies integration with docs_and_kyc_shield.inspect_docs_and_kyc.
"""

from __future__ import annotations

import pytest

from docs_and_kyc_shield import inspect_docs_and_kyc
from tg_web_fetcher import parse_tg_web_html


def _build_tg_web_html(
    messages: list[tuple[int, str, str]],
    *,
    channel: str = "kz_freelance_feed",
    channel_title: str = "KZ Freelance Orders",
) -> str:
    """Build minimal t.me/s/{channel} preview HTML.

    Each entry in ``messages`` is ``(msg_id, inner_text_html, extra_block_html)``.
    """
    blocks: list[str] = []
    for msg_id, inner_text_html, extra_block_html in messages:
        blocks.append(
            f'<div class="tgme_widget_message_wrap js-widget_message_wrap">'
            f'<div class="tgme_widget_message text_not_supported_wrap js-widget_message" '
            f'data-post="{channel}/{msg_id}">'
            f'<div class="tgme_widget_message_bubble">'
            f'<div class="tgme_widget_message_text js-message_text" dir="auto">'
            f'{inner_text_html}'
            f'</div>'
            f'{extra_block_html}'
            f'<div class="tgme_widget_message_footer compact js-message_footer">'
            f'<time datetime="2025-05-01T10:{msg_id % 60:02d}:00+00:00" class="time">10:00</time>'
            f'</div>'
            f'</div>'
            f'</div>'
            f'</div>'
        )
    return (
        "<html><body>"
        f'<div class="tgme_channel_info_header_title">{channel_title}</div>'
        + "".join(blocks)
        + "</body></html>"
    )


def test_parse_extracts_hidden_anchor_and_inline_button_urls() -> None:
    """Hidden <a href> and inline button URLs are saved to tags and appended to text."""
    html = _build_tg_web_html(
        [
            (
                101,
                (
                    'Нужен Python-бот для магазина, оплата напрямую. '
                    '<a href="https://kwork.ru/projects/123">Откликнуться здесь</a>'
                ),
                (
                    '<div class="tgme_widget_message_inline_keyboard">'
                    '<a class="tgme_widget_message_inline_button" '
                    'href="https://www.fl.ru/projects/456" target="_blank">'
                    'Открыть задачу</a>'
                    '</div>'
                ),
            )
        ]
    )

    items = parse_tg_web_html(html, channel="kz_freelance_feed", limit=10)
    assert len(items) == 1
    item = items[0]

    assert "url:https://kwork.ru/projects/123" in item.tags
    assert "url:https://www.fl.ru/projects/456" in item.tags
    assert "Links: " in item.text
    assert "https://kwork.ru/projects/123" in item.text
    assert "https://www.fl.ru/projects/456" in item.text
    # Plain body stays free of appended hidden links
    assert "https://kwork.ru/projects/123" not in item.body
    assert "https://www.fl.ru/projects/456" not in item.body


def test_hidden_platform_links_blocked_by_docs_and_kyc_shield() -> None:
    """Parsed item with hidden kwork.ru / fl.ru links is blocked as platform_kyc_wall."""
    html = _build_tg_web_html(
        [
            (
                102,
                (
                    'Срочно нужен парсер сайтов на Python, бюджет 50000 тг. '
                    '<a href="https://kwork.ru/projects/123">Перейти к заказу</a>'
                ),
                (
                    '<div class="tgme_widget_message_inline_keyboard">'
                    '<a class="tgme_widget_message_inline_button" '
                    'href="https://www.fl.ru/projects/456">Детали</a>'
                    '</div>'
                ),
            )
        ]
    )

    item = parse_tg_web_html(html, channel="kz_freelance_feed", limit=10)[0]
    outbound_urls = [tag[4:] for tag in item.tags if tag.startswith("url:")]

    # Blocked when passing structured outbound_urls
    verdict_meta = inspect_docs_and_kyc(
        item.text,
        title=item.title,
        url=item.url,
        contact=item.contact,
        outbound_urls=outbound_urls,
        source_key=item.source_key,
    )
    assert verdict_meta.blocked is True
    assert verdict_meta.category == "platform_kyc_wall"
    assert any("kwork.ru" in s.lower() or "fl.ru" in s.lower() for s in verdict_meta.matched_signals)

    # Also blocked purely via item.text containing appended 'Links: ...'
    verdict_text_only = inspect_docs_and_kyc(item.text, title=item.title, url=item.url)
    assert verdict_text_only.blocked is True
    assert verdict_text_only.category == "platform_kyc_wall"


def test_extracts_kz_whatsapp_link_when_no_username() -> None:
    """WhatsApp link is extracted into item.contact when no @username is present."""
    html = _build_tg_web_html(
        [
            (
                201,
                (
                    'Нужен Telegram-бот для записи клиентов в Алматы. '
                    'Пишите в <a href="https://wa.me/77015551234">WhatsApp</a>.'
                ),
                "",
            )
        ]
    )

    item = parse_tg_web_html(html, channel="kz_freelance_feed", limit=10)[0]
    assert item.contact == "https://wa.me/77015551234"
    assert item.author == "https://wa.me/77015551234"


@pytest.mark.parametrize(
    ("phone_text", "expected_contact"),
    [
        ("+7 707 123-45-67", "+7 707 123-45-67"),
        ("8 747 987 65 43", "8 747 987 65 43"),
    ],
)
def test_extracts_kz_phone_number_when_no_username(
    phone_text: str,
    expected_contact: str,
) -> None:
    """KZ phone numbers are extracted into item.contact when no @username is present."""
    html = _build_tg_web_html(
        [
            (
                202,
                f"Сделать лендинг для салона в Астане. Звонить: {phone_text}",
                "",
            )
        ]
    )

    item = parse_tg_web_html(html, channel="kz_freelance_feed", limit=10)[0]
    assert item.contact == expected_contact
    assert item.author == expected_contact


def test_direct_contact_order_with_kaspi_passes_shield_cleanly() -> None:
    """Direct-contact order with @client_kz and Kaspi payment passes inspect_docs_and_kyc."""
    html = _build_tg_web_html(
        [
            (
                301,
                (
                    "Нужен скрипт автоматизации Excel на Python. "
                    "Оплата напрямую на Kaspi без документов. Писать @client_kz"
                ),
                "",
            )
        ]
    )

    item = parse_tg_web_html(html, channel="kz_freelance_feed", limit=10)[0]
    assert item.contact == "@client_kz"

    outbound_urls = [tag[4:] for tag in item.tags if tag.startswith("url:")]
    verdict = inspect_docs_and_kyc(
        item.text,
        title=item.title,
        url=item.url,
        contact=item.contact,
        outbound_urls=outbound_urls,
        source_key=item.source_key,
    )
    assert verdict.blocked is False
    assert verdict.is_verified_no_docs is True
    assert verdict.category == "verified_no_docs"


def test_channel_own_tme_links_not_treated_as_blocked_wall() -> None:
    """Links pointing to the channel itself (t.me/<channel>) are excluded and not blocked."""
    channel = "kz_freelance_feed"
    html = _build_tg_web_html(
        [
            (
                401,
                (
                    'Нужен верстальщик для адаптивного сайта. '
                    f'Предыдущий пост: <a href="https://t.me/{channel}/399">смотреть</a>. '
                    'Писать @direct_buyer'
                ),
                "",
            )
        ],
        channel=channel,
    )

    item = parse_tg_web_html(html, channel=channel, limit=10)[0]
    assert item.contact == "@direct_buyer"
    assert not any(f"t.me/{channel}" in tag for tag in item.tags if tag.startswith("url:"))
    assert "Links: " not in item.text

    outbound_urls = [tag[4:] for tag in item.tags if tag.startswith("url:")]
    verdict = inspect_docs_and_kyc(
        item.text,
        title=item.title,
        url=item.url,
        contact=item.contact,
        outbound_urls=outbound_urls,
        source_key=item.source_key,
    )
    assert verdict.blocked is False
    assert verdict.category == "clean"
