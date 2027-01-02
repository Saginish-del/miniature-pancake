"""Automated tests for Floor of Art — Netzach RP web backend and bundle."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import contracts
import prompt_builder
import storage


def test_storage_bootstrap_and_sessions() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        st = storage.RPStorage(Path(tmp))
        chars = st.list_characters()
        assert any(c["id"] == "netzach_lor" for c in chars)

        sess = st.ensure_default_session("netzach_lor")
        assert sess["char_id"] == "netzach_lor"
        assert len(sess["messages"]) == 1
        assert sess["messages"][0]["role"] == "assistant"
        assert "Малкут" in sess["messages"][0]["swipes"][0]

        sess_after_user = st.append_message(sess["id"], "user", "*Делаю шаг вперёд.*", is_ooc=False)
        assert sess_after_user is not None
        assert sess_after_user["messages"][-1]["role"] == "user"

        sess_after_bot = st.append_message(sess["id"], "assistant", "\"Первый вариант\"", is_ooc=False)
        bot_msg_id = sess_after_bot["messages"][-1]["id"]
        sess_after_swipe = st.add_swipe(sess["id"], bot_msg_id, "\"Второй вариант\"")
        assert len(sess_after_swipe["messages"][-1]["swipes"]) == 2
        assert sess_after_swipe["messages"][-1]["active_swipe"] == 1

        sess_after_edit = st.update_message_swipe(sess["id"], bot_msg_id, 1, "\"Правка второго\"")
        assert sess_after_edit["messages"][-1]["swipes"][1] == "\"Правка второго\""

        fname, ctype, body = st.export_session(sess["id"], fmt="txt")
        assert fname.endswith(".txt")
        assert "text/plain" in ctype
        assert "Правка второго" in body

        reset = st.reset_session(sess["id"])
        assert reset is not None
        assert len(reset["messages"]) == 1


def test_prompt_builder_embeds_user_system_note() -> None:
    char = dict(contracts.NETZACH_CHARACTER)
    sys_prompt = prompt_builder.build_system_prompt(
        char,
        user_name="Гость",
        user_persona="Безжалостный боец.",
        memories=["Малкут, Йесод и Ход мертвы"],
    )
    assert "PRIORITY RULE — Гость AUTHORITY" in sys_prompt
    assert "CHARACTERIZATION & INTERNAL THOUGHTS" in sys_prompt
    assert "NPC WORLD SIMULATION" in sys_prompt
    assert "FORMATTING:" in sys_prompt
    assert "Малкут, Йесод и Ход мертвы" in sys_prompt
    assert "{{user}}" not in sys_prompt
    assert "{{char}}" not in sys_prompt


def test_tagged_character_parser() -> None:
    sample = """
[NAME]
Роланд
[TAGLINE]
Фиксер 9-го ранга в чёрном костюме
[PERSONA]
Уставший фиксер с чёрными перчатками.
[SCENARIO]
Зал Библиотеки.
[GREETING]
*Поправляет галстук.* 'Вот это день.' "Привет."
"""
    parsed = prompt_builder.parse_tagged_character(sample)
    assert parsed["name"] == "Роланд"
    assert "Фиксер" in parsed["tagline"]
    assert "Привет." in parsed["greeting"]


if __name__ == "__main__":
    test_storage_bootstrap_and_sessions()
    test_prompt_builder_embeds_user_system_note()
    test_tagged_character_parser()
    print("ALL UNIT TESTS PASSED")
