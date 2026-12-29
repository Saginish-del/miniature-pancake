"""Pytest suite for batch_report_exporter.py (standalone dark-mode HTML reports)."""

from __future__ import annotations

from pathlib import Path

from batch_report_exporter import export_scan_report_html, write_html_report
from contracts import Lead, ScanReport


def _sample_leads() -> list[Lead]:
    return [
        Lead(
            chat_id="kzfreelance",
            message_id=101,
            title="Telegram бот на Python (Kaspi)",
            text="Нужен бот на aiogram 3. Оплата 150 000 тенге на Kaspi Gold, без ИП и договора. Пишите @client_kz",
            budget="150 000 ₸",
            budget_usd=300.0,
            stack=["python", "aiogram"],
            relevance_score=92,
            is_kzt_payment=True,
            is_crypto_payment=False,
            contact="@client_kz",
            msg_link="https://t.me/kzfreelance/101",
            source_type="tg_web",
            source_key="tg_web:kzfreelance",
            draft_reply="Привет! Сделаю aiogram 3 бота за 3 дня, оплата Kaspi подходит.",
        ),
        Lead(
            chat_id="superteam:bounty",
            message_id=102,
            title="Solana Security Audit Bounty",
            text="Audit Rust/Python tooling for Solana. Reward: 1500 USDC, no KYC required.",
            budget="1500 USDC",
            budget_usd=1500.0,
            stack=["python", "rust", "solana"],
            relevance_score=96,
            is_kzt_payment=False,
            is_crypto_payment=True,
            contact="https://earn.superteam.fun/listings/bounty/demo",
            msg_link="https://earn.superteam.fun/listings/bounty/demo",
            source_type="superteam",
            source_key="superteam:bounty",
        ),
    ]


def test_export_scan_report_html_from_dict() -> None:
    report = {
        "fetched_total": 42,
        "leads_matched": 2,
        "legal_docs_rejected": 5,
        "platform_kyc_wall_rejected": 8,
        "prefiltered_out": 20,
        "deduped": 7,
    }
    html_out = export_scan_report_html(report, _sample_leads())
    assert "<!DOCTYPE html>" in html_out
    assert "Telegram бот на Python (Kaspi)" in html_out
    assert "Solana Security Audit Bounty" in html_out
    assert "copy-btn" in html_out
    # Standalone: no external CDN script/stylesheet links
    assert "cdn.jsdelivr.net" not in html_out
    assert "unpkg.com" not in html_out


def test_export_scan_report_html_from_scan_report_dataclass() -> None:
    report = ScanReport(
        fetched_items=15,
        new_leads=2,
        prefiltered_out=8,
        legal_docs_rejected=3,
    )
    html_out = export_scan_report_html(report, _sample_leads())
    assert "<!DOCTYPE html>" in html_out
    assert "Solana Security Audit Bounty" in html_out


def test_export_html_escapes_xss_and_blocks_unsafe_urls() -> None:
    evil = Lead(
        chat_id="xss",
        message_id=999,
        title='<script>alert("xss")</script>',
        text='<img src=x onerror=alert(1)> payload "quoted"',
        contact='"><svg onload=alert(1)>',
        msg_link="javascript:alert(document.cookie)",
        draft_reply="</script><script>alert(2)</script>",
        relevance_score=80,
    )
    html_out = export_scan_report_html({"fetched_total": 1}, [evil])
    assert '<script>alert("xss")</script>' not in html_out
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in html_out
    assert 'href="javascript:' not in html_out
    assert "<svg onload=alert(1)>" not in html_out


def test_export_html_empty_leads() -> None:
    html_out = export_scan_report_html({"fetched_total": 0}, [])
    assert "<!DOCTYPE html>" in html_out


def test_write_html_report_creates_dirs_and_writes_utf8(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "reports" / "scan_v3.html"
    written = write_html_report({"fetched_total": 2}, _sample_leads(), target)
    assert written == target
    assert target.exists()
    content = target.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    assert "Kaspi" in content
