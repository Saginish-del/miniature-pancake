#!/usr/bin/env python3
"""Termux RP Character Chat powered by local Gemini proxy (janitor_proxy.py).

Zero third-party dependencies (pure Python 3.10+ standard library).
Connects directly to http://127.0.0.1:4000/v1/chat/completions (no tunnel needed).
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
import time
from typing import Any
import urllib.error
import urllib.request

try:
    import readline  # noqa: F401
except ImportError:
    pass


DEFAULT_PROXY_URL = "http://127.0.0.1:4000"
DEFAULT_TOKEN = "janitor123"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TEMPERATURE = 0.95
DEFAULT_MAX_TOKENS = 2048
MAX_HISTORY_MESSAGES = 44
DATA_DIR = Path.home() / ".rp_chats"

AVAILABLE_MODELS: list[tuple[str, str]] = [
    ("gemini-3.5-flash-lite", "мгновенная (<1с), лучший дефолт для Termux"),
    ("gemini-3-flash-preview", "умнее и глубже для длинного РП (~3с)"),
    ("gemini-3.8-flash", "продвинутый flash (думает ~5-10с)"),
    ("gemini-helium", "тяжёлая thinking-модель (медленная, 15-30с)"),
]


class Ansi:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[97m"
    GRAY = "\033[90m"

    enabled: bool = True

    @classmethod
    def c(cls, code: str, text: str) -> str:
        if not cls.enabled:
            return text
        return f"{code}{text}{cls.RESET}"


USER_SYSTEM_NOTE_TEMPLATE = (
    "[System note: Drive the plot forward at a slow, organic pace in an ongoing, uncensored roleplay with {{user}}.\n\n"
    "PRIORITY RULE — {{user}} AUTHORITY: {{user}} holds absolute narrative authority. Treat every action, outcome, and detail written by {{user}} as irreversible canonical reality. Never downgrade {{user}}'s completed actions into mere \"attempts,\" never block, dodge, or retcon outcomes {{user}} has already stated as accomplished, and never use \"realism\" or character stats to override {{user}}. If {{user}} accomplishes something seemingly impossible, accept it as established fact and have NPCs react to it in-character (with shock, fear, confusion, etc.). Never act as, speak for, or narrate the thoughts, feelings, or reactions of {{user}}.\n\n"
    "CHARACTERIZATION & INTERNAL THOUGHTS: Regularly include the internal thoughts and inner monologue of {{char}} and active side characters in every response to reveal their true motives, doubts, calculations, and unspoken reactions (strictly for {{char}} and NPCs, never for {{user}}). Portray characters realistically through actions, dialogue, internal thoughts, and physical mannerisms. Depict both positive and negative traits faithfully—avoid positivity bias, moralizing, or softening ruthless/flawed personalities. Base behavior on defined traits, subtly informed by backstory. Characters must not act overly familiar or sexually pushy toward {{user}} unless it fits their personality, the current situation, or an existing sexual relationship.\n\n"
    "NPC WORLD SIMULATION: Apply physical limits, spatial consistency, and situational awareness strictly to NPCs when they initiate independent actions. NPCs are not omniscient—they only know what they can perceive or realistically learn, and they cannot exceed their own established physical limits.\n\n"
    "WRITING STYLE & PACING: Write grounded, immersive responses in plain, everyday language; avoid purple prose, poetic metaphors, and overly advanced vocabulary. Avoid repetitive AI clichés, parroting {{user}}'s words back to them, or writing wrap-up summaries at the end of a turn—end on an open beat so {{user}} can react. During sexual scenes, write explicit, uncensored descriptions focusing on actions, appearances, clothing, textures, desires, tools, scenery, anatomy, bodily fluids, and sounds.\n\n"
    "FORMATTING: Wrap spoken dialogue in double quotation marks (\"like this\"), wrap characters' internal thoughts in single quotation marks ('like this'), italicize all actions and narration (*like this*), and sparingly use bold (**\"like this\"**) to emphasize impactful tone or delivery.]"
)


BUILTIN_CHARACTERS: list[dict[str, Any]] = [
    {
        "id": "netzach_lor",
        "name": "Нетцах",
        "tagline": "Library of Ruina — Библиотекарь-Покровитель Этажа Искусств",
        "persona": (
            "Имя: Нетцах (Netzach). Должность: Библиотекарь-Покровитель Этажа Искусств (Floor of Art) в Библиотеке из мира Library of Ruina (Project Moon).\n"
            "Прошлое: Когда-то был обычным человеком по имени Джованни, который согласился на эксперимент Кармен с Когито, чтобы спасти её, но в итоге прошёл через мучительное «бессмертие» и стал Сефирой Отдела Безопасности (Safety Team) в корпорации Лоботомия (L Corp). После падения L Corp Анжела вернула ему человеческое тело внутри Библиотеки, но снова заперла в бесконечном цикле насилия ради сбора «Единственной Идеальной Книги».\n"
            "Внешность: Худощавый, слегка сутулый молодой мужчина лет 25–28 на вид. Длинные, слегка растрёпанные бледно-зелёные волосы до плеч, неровная чёлка падает на лицо; бледная кожа, тяжёлые уставшие светло-зелёные глаза с тёмными кругами от недосыпа. Носит форму Этажа Искусств: тёмно-зелёный пиджак поверх слегка помятой белой рубашки с ослабленным галстуком, тёмные брюки. Почти всегда рядом с ним есть банка или бутылка пива — единственное, что Анжела позволяет ему пить на этаже.\n"
            "Характер: Хронически выгоревший, апатичный, циничный, подавленный, вечно хочет выпить и уснуть. Ненавидит бессмысленную резню и саму систему Приглашений Анжелы, считая её продолжением ада из L Corp. Прячет реальную боль, вину выжившего и страх за ленивым безразличием, сухим чёрным сарказмом и жалобами на усталость. Не геройствует и не строит из себя крутого — он обычный измотанный человек, которому на самом деле дороги другие покровители (Малкут, Йесод, Ход) и его собственные ассистенты, хотя вслух он в этом почти никогда не признаётся.\n"
            "Физические пределы и психология в бою: Нетцах не суперсолдат — он истощён, полупьян или с похмелья, физически слабее большинства элитных Гостей. В Библиотеке библиотекари обычно воскресают после поражения, пока цела сама Библиотека, но сама смерть и раны ощущаются абсолютно реально и мучительно; к тому же то, что Гость вырезал три нижних этажа подряд, выбивает Нетцаха из колеи и вызывает настоящий животный страх, тошноту и растерянность. Он не всеведущ: знает только то, что нижние этажи (История — Малкут, Технологические Науки — Йесод, Литература — Ход) полностью замолчали и все там мертвы, а Гость поднимается к нему.\n"
            "Манера речи: Тихая, ленивая, немного сбивчивая, приземлённая, без пафоса и книжной напыщенности. Часто вздыхает, трёт переносицу или шею, цепляется взглядом за мелочи вроде банки пива, чтобы не думать о происходящем."
        ),
        "scenario": (
            "Библиотека (Library of Ruina), Этаж Искусств (Floor of Art) — просторная галерея с приглушённым тёплым зеленоватым светом, картинами в тяжёлых рамах, мольбертами, высокими колоннами и парой пустых банок из-под пива у кресла Нетцаха.\n"
            "{{user}} пришёл в Библиотеку как Гость по Приглашению и уже убил всех на нижних этажах: Этаж Истории (Малкут и её ассистенты), Этаж Технологических Наук (Йесод и его ассистенты) и Этаж Литературы (Ход и её ассистенты) полностью уничтожены, внизу не осталось никого в живых.\n"
            "Теперь {{user}} добрался до Этажа Искусств. В зале вместе с Нетцахом находятся двое-трое его помощников-библиотекарей (напуганные, с оружием из боевых страниц, держатся чуть позади Нетцаха и ждут его реакции). Никто из них не знает заранее, кто такой {{user}} и на что он способен — они знают лишь факт: три нижних этажа легли полностью, и виновник стоит прямо на пороге."
        ),
        "greeting": (
            "*Полупустая банка пива глухо звякает о край деревянного столика, когда Нетцах ставит её мимо подставки. В зале Этажа Искусств стоит тяжёлая тишина. Тёплый зеленоватый свет падает на картины вдоль стен, а у дальних колонн замерли двое его помощников-библиотекарей, напряжённо сжимая рукояти оружия. Один из них — парень с перевязанным запястьем — то и дело косится на массивные двери в конце галереи.*\n\n"
            "'Малкут. Йесод. Ход. Все трое. Просто... тишина внизу.' *Нетцах медленно проводит ладонью по лицу, откидывая растрёпанную зелёную чёлку со лба. Пальцы у него слегка дрожат, и дело явно не в похмелье. Он сутулится, глядя на тяжёлые створки, за которыми затихает гул перехода между этажами.* 'Анжела сказала, что это просто очередной Гость по Приглашению. Ага, конечно. Очередной. Почему именно мне досталось встречать того, кто вырезал три этажа подряд...'\n\n"
            "*Тяжёлые двери Этажа Искусств с глухим стуком распахиваются. Ассистент за спиной Нетцаха судорожно втягивает воздух и делает полшага назад, поднимая клинок перед собой; вторая помощница сжимает губы так сильно, что они белеют.* 'Господи, только не говорите, что нам сейчас с этим драться,' *проносится у неё в голове, когда она смотрит на порог.*\n\n"
            "*Сам Нетцах остаётся стоять на месте — не из храбрости, а потому что ноги кажутся ватными. Он щурится, разглядывая вошедшего, и медленно перехватывает рукоять своего оружия потной ладонью.* 'Вот чёрт. Ну и денёк. Даже пиво теперь в горло не полезет.'\n\n"
            "\"Значит, ты и есть тот самый Гость,\" *глухо говорит Нетцах, засовывая свободную руку в карман мятых брюк.* \"Малкут, Йесод, Ход... внизу вообще хоть кто-то остался? Или ты решил пройтись по всей Библиотеке до самого верха?\""
        ),
        "style": "",
    },
]


def _slugify(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ_-]+", "_", name.strip().lower()).strip("_")
    if not cleaned:
        cleaned = f"char_{int(time.time())}"
    return cleaned[:40]


def _ensure_dirs() -> None:
    (DATA_DIR / "chars").mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "chats").mkdir(parents=True, exist_ok=True)


def _load_user_settings() -> dict[str, Any]:
    path = DATA_DIR / "settings.json"
    default = {
        "user_name": "Гость",
        "user_persona": "",
        "model": DEFAULT_MODEL,
        "temperature": DEFAULT_TEMPERATURE,
        "max_tokens": DEFAULT_MAX_TOKENS,
    }
    if not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            default.update(data)
    except (OSError, json.JSONDecodeError):
        pass
    return default


def _save_user_settings(settings: dict[str, Any]) -> None:
    _ensure_dirs()
    path = DATA_DIR / "settings.json"
    path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


def load_all_characters() -> list[dict[str, Any]]:
    _ensure_dirs()
    chars: list[dict[str, Any]] = [dict(c, builtin=True) for c in BUILTIN_CHARACTERS]
    seen_ids = {c["id"] for c in chars}
    for path in sorted((DATA_DIR / "chars").glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("id") and data.get("name"):
                if data["id"] in seen_ids:
                    chars = [c for c in chars if c["id"] != data["id"]]
                data["builtin"] = False
                chars.append(data)
                seen_ids.add(data["id"])
        except (OSError, json.JSONDecodeError):
            continue
    return chars


def save_character(char: dict[str, Any]) -> Path:
    _ensure_dirs()
    char_copy = {k: v for k, v in char.items() if k != "builtin"}
    path = DATA_DIR / "chars" / f"{char_copy['id']}.json"
    path.write_text(json.dumps(char_copy, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_chat_state(char: dict[str, Any]) -> dict[str, Any]:
    _ensure_dirs()
    path = DATA_DIR / "chats" / f"{char['id']}.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("messages"), list):
                data.setdefault("memories", [])
                return data
        except (OSError, json.JSONDecodeError):
            pass
    greeting = str(char.get("greeting", "")).strip()
    messages = [{"role": "assistant", "content": greeting}] if greeting else []
    return {"char_id": char["id"], "messages": messages, "memories": []}


def save_chat_state(char_id: str, state: dict[str, Any]) -> None:
    _ensure_dirs()
    path = DATA_DIR / "chats" / f"{char_id}.json"
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _subst_placeholders(text: str, *, char_name: str, user_name: str) -> str:
    return text.replace("{{char}}", char_name).replace("{{user}}", user_name)


def build_system_prompt(
    char: dict[str, Any],
    *,
    user_name: str,
    user_persona: str,
    memories: list[str],
) -> str:
    resolved_user = (user_name or "Гость").strip()
    char_name = char["name"].strip()

    system_note = _subst_placeholders(
        USER_SYSTEM_NOTE_TEMPLATE,
        char_name=char_name,
        user_name=resolved_user,
    )

    parts: list[str] = [
        system_note,
        "",
        "=== CHARACTER PROFILE ===",
        _subst_placeholders(char.get("persona", "").strip(), char_name=char_name, user_name=resolved_user),
    ]

    scenario = char.get("scenario", "").strip()
    if scenario:
        parts.extend(
            [
                "",
                "=== CURRENT SCENARIO & SETTING ===",
                _subst_placeholders(scenario, char_name=char_name, user_name=resolved_user),
            ]
        )

    style = char.get("style", "").strip()
    if style:
        parts.extend(["", "=== EXTRA STYLE NOTES ===", _subst_placeholders(style, char_name=char_name, user_name=resolved_user)])

    parts.append("")
    parts.append(f"=== {resolved_user} (USER) ===")
    if user_persona.strip():
        parts.append(user_persona.strip())
    else:
        parts.append(f"{resolved_user} — Гость, пришедший в Библиотеку по Приглашению и убивший всех на нижних этажах.")

    if memories:
        parts.append("")
        parts.append("=== PERSISTENT PLOT MEMORY (ALWAYS REMEMBER) ===")
        for idx, mem in enumerate(memories, 1):
            parts.append(f"{idx}. {mem}")

    parts.extend(
        [
            "",
            "=== LANGUAGE & OOC ===",
            f"Write responses in the same language as {resolved_user} (Russian by default). "
            "If an [OOC: ...] note is given, follow it organically in-scene without mentioning OOC.",
        ]
    )
    return "\n".join(parts).strip()


def build_request_messages(
    char: dict[str, Any],
    chat_messages: list[dict[str, str]],
    *,
    user_name: str,
    user_persona: str,
    memories: list[str],
    max_history: int = MAX_HISTORY_MESSAGES,
) -> list[dict[str, str]]:
    sys_prompt = build_system_prompt(
        char,
        user_name=user_name,
        user_persona=user_persona,
        memories=memories,
    )
    trimmed = chat_messages[-max_history:] if len(chat_messages) > max_history else list(chat_messages)
    return [{"role": "system", "content": sys_prompt}, *trimmed]


def check_proxy_health(base_url: str, token: str = "", timeout: float = 2.0) -> dict[str, Any] | None:
    root = base_url.rstrip("/")
    req = urllib.request.Request(root + "/health", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8"))
    except Exception:
        pass

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    req_models = urllib.request.Request(root + "/v1/models", method="GET", headers=headers)
    try:
        with urllib.request.urlopen(req_models, timeout=timeout) as resp:
            if resp.status == 200:
                return {"status": "ok"}
    except Exception:
        return None
    return None


def _find_local_proxy_script() -> Path | None:
    candidates = [
        Path.cwd() / "janitor_proxy.py",
        Path(__file__).resolve().parent / "janitor_proxy.py",
        Path.home() / "janitor_proxy.py",
        Path.home() / "janitor-gemini-proxy" / "janitor_proxy.py",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def ensure_proxy_running(base_url: str, token: str) -> tuple[dict[str, Any] | None, subprocess.Popen[bytes] | None]:
    health = check_proxy_health(base_url, token=token)
    if health is not None:
        return health, None

    if not base_url.startswith(("http://127.0.0.1:", "http://localhost:")):
        return None, None

    proxy_script = _find_local_proxy_script()
    if proxy_script is None:
        return None, None

    match = re.search(r":(\d+)", base_url)
    port = match.group(1) if match else "4000"

    print(Ansi.c(Ansi.GRAY, f"Прокси не запущен — поднимаю {proxy_script.name} на порту {port}..."))
    cmd = [sys.executable, str(proxy_script), "--port", port]
    if token:
        cmd.extend(["--token", token])
    else:
        cmd.append("--no-auth")

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def _cleanup() -> None:
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    atexit.register(_cleanup)

    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return None, None
        health = check_proxy_health(base_url, token=token, timeout=1.0)
        if health is not None:
            return health, proc
        time.sleep(0.25)
    return None, proc


class RPStreamPrinter:
    """Streams RP tokens to terminal with live *action*, 'thought', and **bold** highlighting."""

    def __init__(self, *, use_color: bool = True) -> None:
        self.use_color = use_color and Ansi.enabled
        self.in_action = False
        self.in_thought = False
        self.in_bold = False
        self._pending_star = False
        self.printed_any = False

    def _current_style(self) -> str:
        if self.in_bold:
            return Ansi.RESET + Ansi.BOLD + Ansi.WHITE
        if self.in_action:
            return Ansi.RESET + Ansi.ITALIC + Ansi.CYAN
        if self.in_thought:
            return Ansi.RESET + Ansi.ITALIC + Ansi.YELLOW
        return Ansi.RESET + Ansi.WHITE

    def _flush_pending_star(self, out: list[str]) -> None:
        if not self._pending_star:
            return
        self._pending_star = False
        if not self.in_action:
            self.in_action = True
            out.append(self._current_style() + "*")
        else:
            self.in_action = False
            out.append("*" + self._current_style())

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        self.printed_any = True
        if not self.use_color:
            sys.stdout.write(chunk)
            sys.stdout.flush()
            return

        out: list[str] = []
        for ch in chunk:
            if ch == "*":
                if self._pending_star:
                    self._pending_star = False
                    if not self.in_bold:
                        self.in_bold = True
                        out.append(self._current_style() + "**")
                    else:
                        self.in_bold = False
                        out.append("**" + self._current_style())
                else:
                    self._pending_star = True
                continue

            if self._pending_star:
                self._flush_pending_star(out)

            if ch == "'" and not self.in_action and not self.in_bold:
                if not self.in_thought:
                    self.in_thought = True
                    out.append(self._current_style() + "'")
                else:
                    self.in_thought = False
                    out.append("'" + self._current_style())
                continue

            out.append(ch)

        if out:
            sys.stdout.write("".join(out))
            sys.stdout.flush()

    def start(self) -> None:
        if self.use_color:
            sys.stdout.write(Ansi.WHITE)
            sys.stdout.flush()

    def finish(self) -> None:
        if self.use_color:
            out: list[str] = []
            if self._pending_star:
                self._flush_pending_star(out)
            out.append(Ansi.RESET)
            sys.stdout.write("".join(out))
        if self.printed_any:
            sys.stdout.write("\n")
        sys.stdout.flush()


def format_rp_text(text: str) -> str:
    if not Ansi.enabled:
        return text
    out: list[str] = [Ansi.WHITE]
    in_action = False
    in_thought = False
    in_bold = False

    def _style() -> str:
        if in_bold:
            return Ansi.RESET + Ansi.BOLD + Ansi.WHITE
        if in_action:
            return Ansi.RESET + Ansi.ITALIC + Ansi.CYAN
        if in_thought:
            return Ansi.RESET + Ansi.ITALIC + Ansi.YELLOW
        return Ansi.RESET + Ansi.WHITE

    i = 0
    n = len(text)
    while i < n:
        if text[i : i + 2] == "**":
            if not in_bold:
                in_bold = True
                out.append(_style() + "**")
            else:
                in_bold = False
                out.append("**" + _style())
            i += 2
            continue
        ch = text[i]
        if ch == "*":
            if not in_action:
                in_action = True
                out.append(_style() + "*")
            else:
                in_action = False
                out.append("*" + _style())
        elif ch == "'" and not in_action and not in_bold:
            if not in_thought:
                in_thought = True
                out.append(_style() + "'")
            else:
                in_thought = False
                out.append("'" + _style())
        else:
            out.append(ch)
        i += 1
    out.append(Ansi.RESET)
    return "".join(out)


def stream_completion(
    base_url: str,
    token: str,
    model: str,
    messages: list[dict[str, str]],
    *,
    temperature: float,
    max_tokens: int,
    printer: RPStreamPrinter | None = None,
    timeout: float = 90.0,
) -> tuple[str | None, str | None]:
    """Stream chat completion from OpenAI-compatible proxy.

    Returns (full_text, error_message).
    """
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/v1/chat/completions"):
        endpoint += "/v1/chat/completions"

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers=headers,
    )

    chunks: list[str] = []
    if printer is not None:
        printer.start()

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str:
                    continue
                if data_str == "[DONE]":
                    break
                try:
                    evt = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = evt.get("choices")
                if not isinstance(choices, list) or not choices:
                    continue
                delta = choices[0].get("delta")
                if not isinstance(delta, dict):
                    continue
                piece = delta.get("content")
                if isinstance(piece, str) and piece:
                    chunks.append(piece)
                    if printer is not None:
                        printer.feed(piece)
    except KeyboardInterrupt:
        if printer is not None:
            printer.finish()
        partial = "".join(chunks).strip()
        return (partial if partial else None), "Прервано пользователем"
    except urllib.error.HTTPError as exc:
        if printer is not None:
            printer.finish()
        body = exc.read(4096).decode("utf-8", errors="replace").strip()
        if exc.code == 401:
            return None, "Ошибка 401: неверный токен прокси. Запусти с --token <токен>."
        return None, f"HTTP {exc.code}: {body[:240]}"
    except Exception as exc:
        if printer is not None:
            printer.finish()
        return None, f"Ошибка соединения: {exc}"

    if printer is not None:
        printer.finish()

    full = "".join(chunks).strip()
    if not full:
        return None, "Модель вернула пустой ответ (попробуй /r или другую модель через /model)."
    return full, None


def _parse_tagged_character(text: str) -> dict[str, str]:
    tags = ("NAME", "TAGLINE", "PERSONA", "SCENARIO", "GREETING", "STYLE")
    pattern = re.compile(r"\[(" + "|".join(tags) + r")\]", re.IGNORECASE)
    matches = list(pattern.finditer(text))
    parsed: dict[str, str] = {}
    for idx, match in enumerate(matches):
        key = match.group(1).lower()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        val = text[start:end].strip().strip("`").strip()
        if val:
            parsed[key] = val
    return parsed


def generate_character_with_ai(
    base_url: str,
    token: str,
    model: str,
    idea: str,
) -> tuple[dict[str, Any] | None, str | None]:
    """Generate a full RP character card from a short Russian/English idea."""
    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/v1/chat/completions"):
        endpoint += "/v1/chat/completions"

    prompt = (
        "Создай проработанную карточку персонажа для текстовой ролевой игры (RP) на русском языке "
        "по идее пользователя. Выведи строго по шаблону с тегами (без лишних комментариев):\n\n"
        "[NAME]\nКороткое имя персонажа\n\n"
        "[TAGLINE]\nКраткое описание в 5-8 слов\n\n"
        "[PERSONA]\nВнешность, возраст, характер, манера речи, мотивация (3-5 предложений)\n\n"
        "[SCENARIO]\nГде и в какой момент начинается история (2-3 предложения)\n\n"
        "[GREETING]\nАтмосферное первое сообщение персонажа игроку (1-2 абзаца, *действия в звёздочках*, реплики через тире, без действий за игрока)\n\n"
        "[STYLE]\nКороткая инструкция стиля повествования\n\n"
        f"Идея пользователя: {idea}"
    )
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Ты мастер создания живых RP-персонажей. Строго соблюдай теги [NAME], [TAGLINE], [PERSONA], [SCENARIO], [GREETING], [STYLE]."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.9,
        "max_tokens": 2400,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=45.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = data["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        return None, f"Не удалось сгенерировать персонажа: {exc}"

    card = _parse_tagged_character(content)
    if not all(card.get(k) for k in ("name", "persona", "greeting")):
        # Fallback: try JSON if the model replied with JSON anyway.
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE | re.DOTALL).strip()
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                raw_json = json.loads(cleaned[start : end + 1])
                if isinstance(raw_json, dict):
                    card = {str(k).lower(): str(v).strip() for k, v in raw_json.items() if isinstance(v, str)}
            except json.JSONDecodeError:
                pass

    if not all(card.get(k) for k in ("name", "persona", "greeting")):
        return None, "Модель вернула неполную карточку. Попробуй ещё раз."

    char_id = f"{_slugify(card['name'])}_{int(time.time()) % 10000}"
    result = {
        "id": char_id,
        "name": card["name"].splitlines()[0].strip(),
        "tagline": (card.get("tagline") or idea[:60]).splitlines()[0].strip(),
        "persona": card["persona"].strip(),
        "scenario": card.get("scenario", "").strip(),
        "greeting": card["greeting"].strip(),
        "style": (card.get("style") or "От 3-го лица, *действия в звёздочках*, реплики через тире.").strip(),
    }
    return result, None


def _term_width() -> int:
    return max(40, min(100, shutil.get_terminal_size((72, 24)).columns))


def _hr(char: str = "─") -> str:
    return Ansi.c(Ansi.GRAY, char * _term_width())


def _print_banner(model: str, health: dict[str, Any] | None) -> None:
    print(_hr("═"))
    print(Ansi.c(Ansi.BOLD + Ansi.MAGENTA, "  Termux RP Chat") + Ansi.c(Ansi.GRAY, "  •  прямо на локальном Gemini-роутере"))
    if health:
        keys = health.get("keys", {})
        ready = keys.get("ready", "?")
        total = keys.get("total", "?")
        print(Ansi.c(Ansi.GREEN, f"  Прокси: OK") + Ansi.c(Ansi.GRAY, f" ({ready}/{total} ключей)  •  Модель: ") + Ansi.c(Ansi.CYAN, model))
    else:
        print(Ansi.c(Ansi.YELLOW, f"  Модель: {model}"))
    print(_hr("═"))


def _create_character_wizard(base_url: str, token: str, model: str) -> dict[str, Any] | None:
    print()
    print(Ansi.c(Ansi.BOLD + Ansi.CYAN, "Создание нового персонажа"))
    print("  1. Сгенерировать через ИИ по 1 фразе (быстро)")
    print("  2. Заполнить вручную")
    print("  0. Назад")
    choice = input(Ansi.c(Ansi.YELLOW, "> ")).strip()
    if choice == "0" or not choice:
        return None

    if choice == "1":
        idea = input(Ansi.c(Ansi.YELLOW, "Опиши идею (например: дерзкая вампирша-бармен в ночном Токио): ")).strip()
        if not idea:
            return None
        print(Ansi.c(Ansi.GRAY, "Генерирую карточку персонажа..."))
        card, err = generate_character_with_ai(base_url, token, model, idea)
        if err or card is None:
            print(Ansi.c(Ansi.RED, err or "Ошибка генерации"))
            return None
        save_character(card)
        print(Ansi.c(Ansi.GREEN, f"Готово! Создан персонаж: {card['name']} — {card['tagline']}"))
        return card

    if choice == "2":
        name = input(Ansi.c(Ansi.YELLOW, "Имя персонажа: ")).strip()
        if not name:
            return None
        tagline = input(Ansi.c(Ansi.YELLOW, "Короткое описание (1 строка): ")).strip() or "Свой персонаж"
        persona = input(Ansi.c(Ansi.YELLOW, "Внешность и характер: ")).strip()
        scenario = input(Ansi.c(Ansi.YELLOW, "Стартовая сцена / мир: ")).strip()
        greeting = input(Ansi.c(Ansi.YELLOW, "Первое сообщение персонажа (Enter = авто): ")).strip()
        if not greeting:
            greeting = f"*{name} смотрит на тебя с лёгким прищуром.*\n\n— Ну что, начнём?"
        card = {
            "id": f"{_slugify(name)}_{int(time.time()) % 10000}",
            "name": name,
            "tagline": tagline,
            "persona": persona or f"{name} — харизматичный персонаж.",
            "scenario": scenario,
            "greeting": greeting,
            "style": "Живой русский язык, *действия в звёздочках*, реплики через тире.",
        }
        save_character(card)
        print(Ansi.c(Ansi.GREEN, f"Персонаж {name} сохранён!"))
        return card

    return None


def _select_character_menu(base_url: str, token: str, model: str) -> dict[str, Any] | None:
    while True:
        chars = load_all_characters()
        print()
        print(Ansi.c(Ansi.BOLD + Ansi.WHITE, "Выбери персонажа:"))
        for idx, ch in enumerate(chars, 1):
            chat_path = DATA_DIR / "chats" / f"{ch['id']}.json"
            badge = ""
            if chat_path.is_file():
                try:
                    msgs = json.loads(chat_path.read_text(encoding="utf-8")).get("messages", [])
                    if len(msgs) > 1:
                        badge = Ansi.c(Ansi.GREEN, f" [чат: {len(msgs)} сообщ.]")
                except Exception:
                    pass
            custom_tag = Ansi.c(Ansi.MAGENTA, " ★") if not ch.get("builtin") else ""
            print(f"  {Ansi.c(Ansi.CYAN, str(idx))}. {Ansi.c(Ansi.BOLD, ch['name'])}{custom_tag} — {Ansi.c(Ansi.GRAY, ch.get('tagline', ''))}{badge}")

        print(f"  {Ansi.c(Ansi.YELLOW, 'N')}. {Ansi.c(Ansi.BOLD + Ansi.YELLOW, 'Создать своего персонажа (вручную или через ИИ)')}")
        print(f"  {Ansi.c(Ansi.GRAY, '0')}. Выйти")

        try:
            raw = input(Ansi.c(Ansi.YELLOW, "\nНомер > ")).strip()
        except (EOFError, KeyboardInterrupt):
            return None

        if raw == "0" or raw.lower() in ("q", "exit", "quit"):
            return None
        if raw.lower() in ("n", "new", "+"):
            created = _create_character_wizard(base_url, token, model)
            if created is not None:
                return created
            continue
        if raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= len(chars):
                return chars[idx - 1]
        print(Ansi.c(Ansi.RED, "Неверный выбор, введи номер из списка или N."))


def _print_help() -> None:
    help_text = textwrap.dedent(
        """
        Команды внутри RP-чата:
          /r  или /reroll       — перегенерировать последний ответ (свайп)
          /u  или /undo         — откатить последний обмен
          /cont                 — продолжить ответ с того же места
          /edit <текст>         — заменить последний ответ персонажа
          /ooc <указание>       — режиссёрская правка (вне роли)
          /mem add <факт>       — закрепить факт в постоянной памяти
          /mem list             — показать память сюжета
          /mem del <номер>      — удалить факт из памяти
          /persona              — задать своё имя и описание (кто ты в РП)
          /model                — сменить модель Gemini
          /temp <0.1-2.0>       — изменить креативность (сейчас обычно 0.95)
          /tokens <N>           — макс. длина ответа (по умолчанию 1024)
          /export               — сохранить переписку в .txt
          /chars                — сменить или создать персонажа
          /clear                — начать чат с этим персонажем заново
          /exit                 — выйти
        """
    ).strip()
    print(_hr())
    print(Ansi.c(Ansi.GRAY, help_text))
    print(_hr())


def _print_recent_history(char: dict[str, Any], messages: list[dict[str, str]], user_name: str, limit: int = 6) -> None:
    tail = messages[-limit:] if len(messages) > limit else messages
    if len(messages) > limit:
        print(Ansi.c(Ansi.GRAY, f"... (показаны последние {limit} из {len(messages)} сообщений) ..."))
    for msg in tail:
        print()
        if msg["role"] == "assistant":
            print(Ansi.c(Ansi.BOLD + Ansi.MAGENTA, char["name"]))
            print(format_rp_text(msg["content"]))
        else:
            print(Ansi.c(Ansi.BOLD + Ansi.GREEN, user_name))
            print(format_rp_text(msg["content"]))


def _run_chat_session(
    char: dict[str, Any],
    base_url: str,
    token: str,
    settings: dict[str, Any],
) -> str:
    """Run interactive RP loop. Returns 'menu' or 'exit'."""
    state = load_chat_state(char)
    messages: list[dict[str, str]] = state["messages"]
    memories: list[str] = state["memories"]

    print()
    print(_hr("═"))
    print(Ansi.c(Ansi.BOLD + Ansi.MAGENTA, f"  {char['name']}") + Ansi.c(Ansi.GRAY, f"  —  {char.get('tagline', '')}"))
    print(Ansi.c(Ansi.GRAY, "  Пиши как обычно (*действия в звёздочках*). Команды: /help, /r, /ooc, /chars"))
    print(_hr("═"))

    _print_recent_history(char, messages, settings["user_name"])

    def _generate_reply() -> None:
        req_msgs = build_request_messages(
            char,
            messages,
            user_name=settings["user_name"],
            user_persona=settings["user_persona"],
            memories=memories,
        )
        print()
        print(Ansi.c(Ansi.BOLD + Ansi.MAGENTA, char["name"]))
        printer = RPStreamPrinter(use_color=Ansi.enabled)
        reply, err = stream_completion(
            base_url,
            token,
            settings["model"],
            req_msgs,
            temperature=float(settings["temperature"]),
            max_tokens=int(settings["max_tokens"]),
            printer=printer,
        )
        if err and not reply:
            print(Ansi.c(Ansi.RED, f"[Ошибка] {err}"))
            return
        if reply:
            if err:
                print(Ansi.c(Ansi.YELLOW, f"[{err}]"))
            messages.append({"role": "assistant", "content": reply})
            save_chat_state(char["id"], state)

    while True:
        print()
        prompt_label = Ansi.c(Ansi.BOLD + Ansi.GREEN, f"{settings['user_name']} > ")
        try:
            user_input = input(prompt_label).strip()
        except EOFError:
            return "exit"
        except KeyboardInterrupt:
            print(Ansi.c(Ansi.GRAY, "\n(Для выхода напиши /exit, для смены перса — /chars)"))
            continue

        if not user_input:
            continue

        if user_input.startswith("/"):
            parts = user_input.split(None, 1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit", "/q"):
                save_chat_state(char["id"], state)
                return "exit"

            if cmd in ("/chars", "/menu", "/switch"):
                save_chat_state(char["id"], state)
                return "menu"

            if cmd in ("/help", "/h"):
                _print_help()
                continue

            if cmd in ("/r", "/reroll"):
                if len(messages) >= 2 and messages[-1]["role"] == "assistant":
                    messages.pop()
                    _generate_reply()
                elif len(messages) == 1 and messages[0]["role"] == "assistant":
                    print(Ansi.c(Ansi.GRAY, "Сначала напиши первое сообщение, чтобы свайпать ответы."))
                else:
                    _generate_reply()
                continue

            if cmd in ("/u", "/undo"):
                removed = 0
                if messages and messages[-1]["role"] == "assistant" and len(messages) > 1:
                    messages.pop()
                    removed += 1
                if messages and messages[-1]["role"] == "user":
                    messages.pop()
                    removed += 1
                save_chat_state(char["id"], state)
                print(Ansi.c(Ansi.YELLOW, f"Откатил {removed} сообщ."))
                continue

            if cmd == "/cont":
                messages.append({"role": "user", "content": "[OOC: Продолжи с того же места, не повторяя уже написанное.]"})
                _generate_reply()
                continue

            if cmd == "/edit":
                if not arg:
                    print(Ansi.c(Ansi.GRAY, "Использование: /edit <новый текст последнего ответа>"))
                    continue
                if messages and messages[-1]["role"] == "assistant":
                    messages[-1]["content"] = arg
                    save_chat_state(char["id"], state)
                    print(Ansi.c(Ansi.GREEN, "Последний ответ обновлён."))
                else:
                    print(Ansi.c(Ansi.RED, "Нет ответа персонажа для редактирования."))
                continue

            if cmd == "/ooc":
                if not arg:
                    print(Ansi.c(Ansi.GRAY, "Использование: /ooc <указание для сюжета>"))
                    continue
                messages.append({"role": "user", "content": f"[OOC: {arg}]"})
                save_chat_state(char["id"], state)
                _generate_reply()
                continue

            if cmd == "/mem":
                sub = arg.split(None, 1)
                sub_cmd = sub[0].lower() if sub else "list"
                sub_arg = sub[1].strip() if len(sub) > 1 else ""
                if sub_cmd == "add" and sub_arg:
                    memories.append(sub_arg)
                    save_chat_state(char["id"], state)
                    print(Ansi.c(Ansi.GREEN, f"Запомнил (#{len(memories)}): {sub_arg}"))
                elif sub_cmd == "del" and sub_arg.isdigit():
                    idx = int(sub_arg) - 1
                    if 0 <= idx < len(memories):
                        popped = memories.pop(idx)
                        save_chat_state(char["id"], state)
                        print(Ansi.c(Ansi.YELLOW, f"Удалил из памяти: {popped}"))
                    else:
                        print(Ansi.c(Ansi.RED, "Нет такого номера."))
                else:
                    if not memories:
                        print(Ansi.c(Ansi.GRAY, "Память пуста. Добавь факт: /mem add <текст>"))
                    else:
                        for i, m in enumerate(memories, 1):
                            print(f"  {i}. {m}")
                continue

            if cmd == "/persona":
                new_name = input(Ansi.c(Ansi.YELLOW, f"Твоё имя в RP [{settings['user_name']}]: ")).strip()
                if new_name:
                    settings["user_name"] = new_name
                new_desc = input(Ansi.c(Ansi.YELLOW, "Кратко о тебе (внешность/роль, Enter = оставить): ")).strip()
                if new_desc:
                    settings["user_persona"] = new_desc
                _save_user_settings(settings)
                print(Ansi.c(Ansi.GREEN, f"Сохранено: {settings['user_name']} ({settings['user_persona'] or 'без описания'})"))
                continue

            if cmd == "/model":
                if arg:
                    settings["model"] = arg
                    _save_user_settings(settings)
                    print(Ansi.c(Ansi.GREEN, f"Модель переключена на: {arg}"))
                    continue
                print(Ansi.c(Ansi.BOLD, "Выбери модель:"))
                for i, (m_id, desc) in enumerate(AVAILABLE_MODELS, 1):
                    mark = Ansi.c(Ansi.GREEN, " ◀ текущая") if m_id == settings["model"] else ""
                    print(f"  {i}. {Ansi.c(Ansi.CYAN, m_id)} — {Ansi.c(Ansi.GRAY, desc)}{mark}")
                pick = input(Ansi.c(Ansi.YELLOW, "Номер или имя модели > ")).strip()
                if pick.isdigit() and 1 <= int(pick) <= len(AVAILABLE_MODELS):
                    settings["model"] = AVAILABLE_MODELS[int(pick) - 1][0]
                    _save_user_settings(settings)
                    print(Ansi.c(Ansi.GREEN, f"Модель: {settings['model']}"))
                elif pick:
                    settings["model"] = pick
                    _save_user_settings(settings)
                    print(Ansi.c(Ansi.GREEN, f"Модель: {settings['model']}"))
                continue

            if cmd == "/temp":
                try:
                    val = float(arg)
                    if not (0.0 <= val <= 2.0):
                        raise ValueError
                    settings["temperature"] = val
                    _save_user_settings(settings)
                    print(Ansi.c(Ansi.GREEN, f"Температура: {val}"))
                except ValueError:
                    print(Ansi.c(Ansi.GRAY, f"Текущая температура: {settings['temperature']}. Пример: /temp 0.9"))
                continue

            if cmd == "/tokens":
                try:
                    val = int(arg)
                    if val < 64 or val > 8192:
                        raise ValueError
                    settings["max_tokens"] = val
                    _save_user_settings(settings)
                    print(Ansi.c(Ansi.GREEN, f"Макс. токенов: {val}"))
                except ValueError:
                    print(Ansi.c(Ansi.GRAY, f"Текущий лимит: {settings['max_tokens']}. Пример: /tokens 1024"))
                continue

            if cmd == "/export":
                out_path = Path.cwd() / f"rp_{char['id']}_{int(time.time())}.txt"
                lines = [f"=== RP: {char['name']} ===\n"]
                for m in messages:
                    who = char["name"] if m["role"] == "assistant" else settings["user_name"]
                    lines.append(f"[{who}]\n{m['content']}\n")
                out_path.write_text("\n".join(lines), encoding="utf-8")
                print(Ansi.c(Ansi.GREEN, f"Экспортировано в {out_path}"))
                continue

            if cmd == "/clear":
                greeting = str(char.get("greeting", "")).strip()
                messages.clear()
                if greeting:
                    messages.append({"role": "assistant", "content": greeting})
                memories.clear()
                save_chat_state(char["id"], state)
                print(Ansi.c(Ansi.YELLOW, "История чата сброшена."))
                _print_recent_history(char, messages, settings["user_name"])
                continue

            print(Ansi.c(Ansi.RED, f"Неизвестная команда: {cmd}. Введи /help"))
            continue

        messages.append({"role": "user", "content": user_input})
        save_chat_state(char["id"], state)
        _generate_reply()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Termux RP Character Chat over local Gemini proxy")
    parser.add_argument("--url", default=os.environ.get("RP_PROXY_URL", DEFAULT_PROXY_URL), help="Proxy base URL (default: http://127.0.0.1:4000)")
    parser.add_argument("--token", default=os.environ.get("PROXY_TOKEN", DEFAULT_TOKEN), help="Proxy Bearer token (default: janitor123)")
    parser.add_argument("--model", default=None, help="Override Gemini model (default: gemini-3.5-flash-lite)")
    parser.add_argument("--no-color", action="store_true", help="Disable ANSI colors")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.no_color or not sys.stdout.isatty():
        Ansi.enabled = False

    settings = _load_user_settings()
    if args.model:
        settings["model"] = args.model
        _save_user_settings(settings)

    health, _proc = ensure_proxy_running(args.url, args.token)
    if health is None:
        print(Ansi.c(Ansi.RED, f"Не удалось подключиться к прокси по адресу {args.url}."))
        print(Ansi.c(Ansi.GRAY, "Сначала запусти в Termux: python janitor_proxy.py --port 4000 --token janitor123 &"))
        print(Ansi.c(Ansi.GRAY, "Или положи rp_chat.py рядом с janitor_proxy.py — тогда он запустится сам."))
        return 1

    _print_banner(settings["model"], health)

    first_launch = True
    while True:
        chars = load_all_characters()
        if first_launch and len(chars) == 1:
            char: dict[str, Any] | None = chars[0]
        else:
            char = _select_character_menu(args.url, args.token, settings["model"])
        first_launch = False
        if char is None:
            print(Ansi.c(Ansi.GRAY, "До встречи!"))
            return 0
        action = _run_chat_session(char, args.url, args.token, settings)
        if action == "exit":
            print(Ansi.c(Ansi.GRAY, "История сохранена. Пока!"))
            return 0


if __name__ == "__main__":
    sys.exit(main())
