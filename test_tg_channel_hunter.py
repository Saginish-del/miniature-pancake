"""Offline pytest suite for tg_channel_hunter.py using synthetic t.me/s/ HTML fixtures."""

from __future__ import annotations

import json
from typing import Sequence

import pytest

import tg_channel_hunter as hunter
from tg_channel_hunter import (
    PLATFORM_WALL_MARKERS,
    ChannelAuditResult,
    analyze_channel_html,
    format_leaderboard,
    main,
)


def _wrap_messages(channel: str, messages: Sequence[dict[str, object]]) -> str:
    """Build synthetic Telegram t.me/s/<channel> HTML from message specs."""
    blocks: list[str] = []
    for idx, msg in enumerate(messages, start=1):
        post_id = msg.get("id", idx)
        dt = msg.get("datetime", "2026-10-15T12:00:00+00:00")
        text_html = str(msg.get("text_html", ""))
        buttons = msg.get("buttons", ())
        buttons_html = "".join(
            f'<a class="tgme_widget_message_inline_button url_button" href="{href}">{label}</a>'
            for label, href in buttons
        )
        block = (
            f'<div class="tgme_widget_message_wrap js-widget_message_wrap">'
            f'<div class="tgme_widget_message" data-post="{channel}/{post_id}">'
            f'<div class="tgme_widget_message_text js-message_text">{text_html}</div>'
            f'{buttons_html}'
            f'<div class="tgme_widget_message_footer">'
            f'<a class="tgme_widget_message_date" href="https://t.me/{channel}/{post_id}">'
            f'<time datetime="{dt}"></time></a>'
            f'</div></div></div>'
        )
        blocks.append(block)
    return "<html><body>" + "\n".join(blocks) + "</body></html>"


def test_clean_direct_contact_channel_recommended() -> None:
    """Clean direct-contact freelance channel should score high and get RECOMMEND."""
    html_text = _wrap_messages(
        "direct_dev_jobs",
        [
            {
                "datetime": "2026-10-12T10:00:00+00:00",
                "text_html": (
                    "Нужен Python разработчик на парсер. Бюджет 40000 руб. "
                    "Пишите напрямую @alex_founder"
                ),
            },
            {
                "datetime": "2026-10-14T15:30:00+00:00",
                "text_html": (
                    "Сверстать лендинг на React, оплата в USDT или на карту. "
                    "Контакт: <a href=\"https://t.me/maria_pm\">@maria_pm</a>"
                ),
            },
            {
                "datetime": "2026-10-18T09:15:00+00:00",
                "text_html": (
                    "Доработка бота на aiogram, быстрый фикс. "
                    "Связь в лс @dmitry_tech"
                ),
            },
        ],
    )

    result = analyze_channel_html("@direct_dev_jobs", html_text, min_date="2026-10-01")

    assert isinstance(result, ChannelAuditResult)
    assert result.username == "direct_dev_jobs"
    assert result.is_alive is True
    assert result.latest_date == "2026-10-18"
    assert result.messages_checked == 3
    assert result.direct_contact_count == 3
    assert result.platform_wall_count == 0
    assert result.docs_blocked_count == 0
    assert result.purity_score >= 65
    assert result.verdict == "RECOMMEND"


def test_platform_wall_mirror_channel_with_inline_buttons_rejected() -> None:
    """Mirror channel hiding Kwork/FL.ru/intwork links in inline buttons must be REJECT_PLATFORM_WALL."""
    html_text = _wrap_messages(
        "kwork_mirror_feed",
        [
            {
                "datetime": "2026-10-11T08:00:00+00:00",
                "text_html": "Нужен дизайн логотипа, бюджет 5000 руб. Откликнуться по кнопке:",
                "buttons": [("Откликнуться", "https://kwork.ru/projects/123456")],
            },
            {
                "datetime": "2026-10-12T08:00:00+00:00",
                "text_html": "Сделать скрипт на Python. Детали на бирже.",
                "buttons": [("Перейти", "https://fl.ru/projects/998877")],
            },
            {
                "datetime": "2026-10-13T08:00:00+00:00",
                "text_html": "Настройка рекламы Яндекс.Директ — https://intwork.top/order/42",
            },
            {
                "datetime": "2026-10-14T08:00:00+00:00",
                "text_html": "Нужен копирайтер, пишите @direct_editor",
            },
        ],
    )

    result = analyze_channel_html(
        "https://t.me/s/kwork_mirror_feed",
        html_text,
        min_date="2026-10-01",
    )

    assert "kwork.ru" in PLATFORM_WALL_MARKERS
    assert "fl.ru" in PLATFORM_WALL_MARKERS
    assert "intwork.top" in PLATFORM_WALL_MARKERS
    assert result.username == "kwork_mirror_feed"
    assert result.is_alive is True
    assert result.messages_checked == 4
    assert result.platform_wall_count == 3
    assert result.direct_contact_count == 1
    assert result.verdict == "REJECT_PLATFORM_WALL"


def test_kazakhstan_channel_whatsapp_phone_and_kzt_kaspi() -> None:
    """Kazakhstan channel with wa.me/7701..., +7 707..., and KZT/Kaspi signals."""
    html_text = _wrap_messages(
        "kz_freelance_hub",
        [
            {
                "datetime": "2026-10-16T11:00:00+00:00",
                "text_html": (
                    "Алматы: нужен таргетолог. Оплата на Kaspi, 150 000 тенге (KZT). "
                    "Пишите на WhatsApp: https://wa.me/77015554433"
                ),
            },
            {
                "datetime": "2026-10-17T12:00:00+00:00",
                "text_html": (
                    "Астана: требуется разработчик 1С, бюджет 300000 KZT, оплата Kaspi Gold. "
                    "Звоните +7 707 123 45 67"
                ),
            },
        ],
    )

    result = analyze_channel_html("kz_freelance_hub", html_text, min_date="2026-10-01")

    assert result.is_alive is True
    assert result.messages_checked == 2
    assert result.direct_contact_count == 2
    assert result.kz_hits == 2
    assert result.platform_wall_count == 0
    assert result.verdict == "RECOMMEND"


def test_vacancy_hr_docs_heavy_channel_rejected() -> None:
    """Channel dominated by ИП/ТОО/ГПХ/оклад requirements should be REJECT_DOCS_HEAVY."""
    html_text = _wrap_messages(
        "hr_office_vacancies",
        [
            {
                "datetime": "2026-10-15T09:00:00+00:00",
                "text_html": (
                    "Вакансия: Backend Python. Оформление строго по ТК РФ или ИП/ГПХ, "
                    "официальный оклад 200 000 руб. Контакт @hr_manager_one"
                ),
            },
            {
                "datetime": "2026-10-16T09:00:00+00:00",
                "text_html": (
                    "Ищем DevOps в штат, только договор ГПХ или ТОО, "
                    "белый оклад и соцпакет. Резюме на @hr_manager_two"
                ),
            },
            {
                "datetime": "2026-10-17T09:00:00+00:00",
                "text_html": (
                    "Требуется QA-инженер, трудоустройство по ТК, оклад + премия, "
                    "наличие ИП обязательно. Пишите @hr_manager_three"
                ),
            },
        ],
    )

    result = analyze_channel_html("hr_office_vacancies", html_text, min_date="2026-10-01")

    assert result.is_alive is True
    assert result.messages_checked == 3
    assert result.docs_blocked_count == 3
    assert result.platform_wall_count == 0
    assert result.verdict == "REJECT_DOCS_HEAVY"


def test_snowball_mention_extraction_filters_self_bots_and_reserved() -> None:
    """Snowball extraction should collect candidate handles while ignoring self, bots, and reserved paths."""
    html_text = _wrap_messages(
        "seed_channel",
        [
            {
                "datetime": "2026-10-19T10:00:00+00:00",
                "text_html": (
                    "Подборка заказов от @seed_channel и @alpha_jobs! "
                    "Также смотрите t.me/beta_freelance и @helper_bot. "
                    "Служебные ссылки: https://t.me/joinchat/AbCdEf и https://t.me/share/url"
                ),
            },
            {
                "datetime": "2026-10-20T10:00:00+00:00",
                "text_html": (
                    "Свежие лиды в @beta_freelance и @gamma_orders, "
                    "а также кнопка от @tg_lead0 и @my_search_bot"
                ),
                "buttons": [("Канал", "https://t.me/beta_freelance")],
            },
        ],
    )

    result = analyze_channel_html("seed_channel", html_text, min_date="2026-10-01")

    assert "seed_channel" not in result.discovered_mentions
    assert "helper_bot" not in result.discovered_mentions
    assert "my_search_bot" not in result.discovered_mentions
    assert "joinchat" not in result.discovered_mentions
    assert "share" not in result.discovered_mentions
    assert "tg_lead0" not in result.discovered_mentions
    assert result.discovered_mentions[0] == "beta_freelance"
    assert set(result.discovered_mentions) == {
        "beta_freelance",
        "alpha_jobs",
        "gamma_orders",
    }


def test_empty_invalid_and_stale_html_handling() -> None:
    """Empty, malformed, or stale HTML must yield REJECT_DEAD with safe zeroed counters."""
    empty_res = analyze_channel_html("empty_chan", "", min_date="2026-10-01")
    assert empty_res.username == "empty_chan"
    assert empty_res.is_alive is False
    assert empty_res.messages_checked == 0
    assert empty_res.purity_score == 0
    assert empty_res.verdict == "REJECT_DEAD"
    assert empty_res.discovered_mentions == []

    garbage_res = analyze_channel_html("broken_chan", "<div>no telegram widgets here</div>")
    assert garbage_res.is_alive is False
    assert garbage_res.messages_checked == 0
    assert garbage_res.verdict == "REJECT_DEAD"

    stale_html = _wrap_messages(
        "old_chan",
        [
            {
                "datetime": "2025-05-01T10:00:00+00:00",
                "text_html": "Старый заказ, пишите @old_client",
            }
        ],
    )
    stale_res = analyze_channel_html("old_chan", stale_html, min_date="2026-10-01")
    assert stale_res.messages_checked == 1
    assert stale_res.latest_date == "2025-05-01"
    assert stale_res.is_alive is False
    assert stale_res.purity_score == 0
    assert stale_res.verdict == "REJECT_DEAD"


def test_format_leaderboard_and_cli_json_without_network(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """format_leaderboard and main(--json) should work cleanly with mocked fetch_channel_html."""
    good_html = _wrap_messages(
        "good_ch",
        [
            {
                "datetime": "2026-10-21T12:00:00+00:00",
                "text_html": "Нужен сайт на Django, оплата USDT, пишите @client_one",
            }
        ],
    )
    dead_html = ""

    async def _fake_fetch(username: str, *, timeout: float = 20.0, session: object = None) -> str:
        if username == "good_ch":
            return good_html
        return dead_html

    monkeypatch.setattr(hunter, "fetch_channel_html", _fake_fetch)

    exit_code = main(["dead_ch", "good_ch", "--min-date", "2026-10-01", "--json"])
    assert exit_code == 0

    captured = capsys.readouterr().out
    data = json.loads(captured)
    assert isinstance(data, list)
    assert [item["username"] for item in data] == ["good_ch", "dead_ch"]
    assert data[0]["verdict"] == "RECOMMEND"
    assert data[0]["crypto_hits"] == 1
    assert data[1]["verdict"] == "REJECT_DEAD"

    results = [
        analyze_channel_html("dead_ch", dead_html),
        analyze_channel_html("good_ch", good_html, min_date="2026-10-01"),
    ]
    table = format_leaderboard(results)
    assert "CHANNEL" in table
    assert "@good_ch" in table
    assert "@dead_ch" in table
