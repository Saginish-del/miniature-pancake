from __future__ import annotations

import json
import re
from typing import Any

try:
    from . import contracts
except ImportError:
    import contracts


def subst_placeholders(text: str, *, char_name: str, user_name: str) -> str:
    if not text:
        return ""
    text = re.sub(r"\{\{char\}\}", char_name, text, flags=re.IGNORECASE)
    text = re.sub(r"\{\{user\}\}", user_name, text, flags=re.IGNORECASE)
    return text


def build_system_prompt(
    char: dict[str, Any],
    *,
    user_name: str,
    user_persona: str,
    memories: list[str],
) -> str:
    char_name = char.get("name", "Character")
    system_note_template = char.get("system_note") or contracts.USER_SYSTEM_NOTE_TEMPLATE
    base_prompt = subst_placeholders(system_note_template, char_name=char_name, user_name=user_name)

    sections = [base_prompt]

    persona = char.get("persona", "")
    if persona:
        sections.append(f"=== CHARACTER PROFILE ===\n{persona}")

    scenario = char.get("scenario", "")
    if scenario:
        sections.append(f"=== CURRENT SCENARIO & SETTING ===\n{scenario}")

    if user_persona:
        sections.append(f"=== {user_name} (USER) ===\n{user_persona}")

    if memories:
        mem_list = "\n".join(f"{i+1}. {m}" for i, m in enumerate(memories))
        sections.append(f"=== PERSISTENT PLOT MEMORY (ALWAYS REMEMBER) ===\n{mem_list}")

    sections.append(
        "=== LANGUAGE & OOC ===\n"
        "Respond in the user's language (default Russian). "
        "If the user provides an [OOC: ...] instruction, incorporate it naturally or follow it internally without breaking character immersion or explicitly mentioning OOC in dialogue."
    )

    return subst_placeholders("\n\n".join(sections), char_name=char_name, user_name=user_name)


def extract_active_text(msg: dict[str, Any]) -> str:
    swipes = msg.get("swipes")
    active = msg.get("active_swipe", 0)
    if isinstance(swipes, list) and 0 <= active < len(swipes):
        val = swipes[active]
        if isinstance(val, str):
            return val
    content = msg.get("content", "")
    if isinstance(content, str):
        return content
    return ""


def build_request_messages(
    char: dict[str, Any],
    session: dict[str, Any],
    settings: dict[str, Any],
    *,
    mode: str = "send",
) -> list[dict[str, str]]:
    user_name = settings.get("user_name", "Гость")
    user_persona = settings.get("user_persona", "")
    memories = session.get("memories", [])
    char_name = char.get("name", "Character")

    sys_prompt = build_system_prompt(
        char,
        user_name=user_name,
        user_persona=user_persona,
        memories=memories,
    )
    sys_prompt = subst_placeholders(sys_prompt, char_name=char_name, user_name=user_name)

    messages: list[dict[str, str]] = [{"role": "system", "content": sys_prompt}]

    context_limit = int(settings.get("context_limit", 44))
    raw_msgs = session.get("messages", [])
    trimmed_msgs = raw_msgs[-context_limit:] if context_limit > 0 else raw_msgs

    for msg in trimmed_msgs:
        role = msg.get("role", "user")
        text = extract_active_text(msg)
        if role == "user" and msg.get("is_ooc"):
            if not text.startswith("[OOC:"):
                text = f"[OOC: {text}]"
        messages.append({"role": role, "content": text})

    if mode == "continue":
        messages.append({
            "role": "user",
            "content": "[OOC: Continue seamlessly from exactly where the last message left off without repeating what was already written.]"
        })

    return messages


def parse_tagged_character(text: str) -> dict[str, str]:
    if not text:
        return {}

    cleaned = text.strip()
    if cleaned.startswith("{"):
        try:
            data = json.loads(cleaned)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except json.JSONDecodeError:
            pass

    tags = ["NAME", "TAGLINE", "PERSONA", "SCENARIO", "GREETING"]
    found: dict[str, str] = {}
    current_tag: str | None = None
    current_lines: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        matched_tag = None
        for t in tags:
            if stripped.upper() == f"[{t}]" or stripped.upper().startswith(f"[{t}]"):
                matched_tag = t
                break

        if matched_tag:
            if current_tag:
                found[current_tag.lower()] = "\n".join(current_lines).strip()
            current_tag = matched_tag
            current_lines = []
            remainder = stripped[len(f"[{matched_tag}]"):].strip()
            if remainder:
                current_lines.append(remainder)
        else:
            if current_tag:
                current_lines.append(line)

    if current_tag:
        found[current_tag.lower()] = "\n".join(current_lines).strip()

    return {
        "name": found.get("name", "Неизвестный"),
        "tagline": found.get("tagline", ""),
        "persona": found.get("persona", ""),
        "scenario": found.get("scenario", ""),
        "greeting": found.get("greeting", "Привет."),
    }


def build_character_generation_messages(idea: str) -> list[dict[str, str]]:
    sys_msg = (
        "Ты профессиональный создатель глубоких, проработанных RP-персонажей. "
        "Создай карточку персонажа по следующей идее пользователя в точном теговом формате:\n"
        "[NAME]\nИмя персонажа\n\n"
        "[TAGLINE]\nКороткое описание или цитата\n\n"
        "[PERSONA]\nПодробное описание внешности, характера, прошлого, манеры речи и психологических особенностей\n\n"
        "[SCENARIO]\nСтартовая сцена и обстановка для начала ролевой игры\n\n"
        "[GREETING]\nПервое приветственное сообщение от лица персонажа (с использованием кавычек для диалога \"...\", одинарных кавычек для мыслей '...', и звёздочек для действий *...*).\n\n"
        "Отвечай строго в этом формате без лишних вводных слов."
    )
    user_msg = f"Идея для персонажа: {idea}"
    return [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": user_msg},
    ]
