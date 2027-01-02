# Floor of Art — RP Web Architecture & API Contract

## Directory Layout (`/home/antigravity/tg-scout/tools/rp_web/`)
- `contracts.py` — Shared constants, `NETZACH_CHARACTER`, `USER_SYSTEM_NOTE_TEMPLATE`, `DEFAULT_SETTINGS`, `AVAILABLE_MODELS`.
- `storage.py` — Thread-safe JSON persistence under `~/.rp_chats/web/` (settings, characters, multi-session chats with swipes, memories, export).
- `prompt_builder.py` — Substitutes `{{user}}`/`{{char}}`, builds OpenAI messages list from system note, character card, user persona, persistent memories, and trimmed chat history. Also supports AI character generation via tagged format.
- `proxy_client.py` — Upstream HTTP/SSE streaming client to local `janitor_proxy.py` (`127.0.0.1:4000`), health checks, and auto-launch of `janitor_proxy.py` if present nearby.
- `server.py` — Pure stdlib `ThreadingHTTPServer` serving static files, assets, REST API, and SSE streaming `/api/chat/stream`.
- `static/index.html` — Semantic responsive HTML shell (mobile-first + desktop two-column layout).
- `static/css/tokens.css` — Design tokens (Floor of Art palette: deep charcoal-olive `#101311`, sage `#78ad86`, antique brass `#c9a66b`, typography, spacing, radii, shadows).
- `static/css/layout.css` — App shell, header, responsive sidebar/drawer, backdrop, chat scroll viewport, composer dock.
- `static/css/chat.css` — Message cards, Netzach portrait avatar, RP rich text formatting (`"dialogue"`, `*actions*`, `'thoughts'`, `**bold**`), swipe controls, message action bar, streaming cursor.
- `static/css/modals.css` — Drawer panels (Character Editor, Memory Lorebook, Persona, Sessions, Settings, New Character modal), forms, sliders, toasts.
- `static/js/api.js` — `window.RPApi`: fetch wrappers + SSE stream reader with `AbortController`.
- `static/js/formatter.js` — `window.RPFormatter`: safe HTML-escaping rich RP parser (`*action*`, `'thought'`, `**bold**`, `"dialogue"`), handles partial streaming chunks cleanly.
- `static/js/state.js` — `window.RPState`: centralized reactive client store (character, sessions, activeSession, settings, streaming status, subscribers).
- `static/js/chat_view.js` — `window.RPChatView`: renders message stream, live streaming bubble, swipe arrows `◀ 1/3 ▶`, inline edit, delete/rewind, continue, copy, smart autoscroll.
- `static/js/drawer.js` — `window.RPDrawer`: sidebar/drawer tabs (Персонаж, Память, Сессии, Настройки), live editing of Netzach card/system prompt, user persona, memory CRUD, model/temp/tokens controls, AI new-character modal.
- `static/js/composer.js` — `window.RPComposer`: auto-growing textarea, `RP / OOC` mode toggle, quick mobile insert chips (`*...*`, `"..."`, `...`), Send / Stop button, keyboard shortcuts.
- `static/js/app.js` — Main bootstrap wiring `RPApi`, `RPState`, `RPChatView`, `RPDrawer`, `RPComposer`, proxy health indicator, toasts.

## Data Shapes (JSON)
### Message
```json
{
  "id": "msg_<hex>",
  "role": "assistant" | "user",
  "swipes": ["text variant 0", "text variant 1"],
  "active_swipe": 0,
  "is_ooc": false,
  "created_at": 1700000000
}
```
### Session
```json
{
  "id": "sess_<hex>",
  "char_id": "netzach_lor",
  "title": "Этаж Искусств — #1",
  "messages": [ ... ],
  "memories": ["Малкут, Йесод и Ход мертвы"],
  "created_at": 1700000000,
  "updated_at": 1700000000
}
```

## REST & SSE API Endpoints (all under `http://127.0.0.1:5000`)
- `GET /` → serves `static/index.html`
- `GET /static/<path>` → serves CSS/JS
- `GET /assets/<name>` → serves `netzach.jpg` and `floor_of_art.jpg`
- `GET /api/health` → `{"ok": true, "proxy": {"ok": bool, "url": str, "keys": {...}}, "models": [...]}`
- `GET /api/bootstrap` → `{"settings": {...}, "characters": [...], "active_char_id": "netzach_lor", "sessions": [...], "active_session": {...}, "models": [...], "proxy": {...}}`
- `GET /api/settings` / `PUT /api/settings` → read/update settings JSON
- `GET /api/characters` / `POST /api/characters` / `PUT /api/characters/<char_id>` / `DELETE /api/characters/<char_id>`
- `POST /api/characters/generate` → `{"idea": "..."}` → returns generated character card JSON
- `GET /api/sessions?char_id=<id>` → `{"sessions": [...]}`
- `POST /api/sessions` → `{"char_id": "...", "title": "..."}` → creates new session initialized with character greeting
- `GET /api/sessions/<sess_id>` → full session JSON
- `PUT /api/sessions/<sess_id>` → update title, memories, or messages
- `DELETE /api/sessions/<sess_id>` → deletes session
- `POST /api/sessions/<sess_id>/reset` → resets messages to character greeting
- `GET /api/sessions/<sess_id>/export?format=txt|json` → downloadable transcript
- `POST /api/chat/stream` → SSE (`text/event-stream`)
  - Request JSON: `{"session_id": "...", "mode": "send"|"reroll"|"continue", "content": "...", "is_ooc": false}`
  - Server persists user message (for `send`), streams Gemini chunks as:
    - `data: {"type": "start", "message_id": "...", "swipe_index": 0}\n\n`
    - `data: {"type": "token", "text": "..."}\n\n`
    - `data: {"type": "done", "message": {...}, "session": {...}}\n\n`
    - `data: {"type": "error", "message": "..."}\n\n`
  - If client aborts mid-stream, server still saves partial non-empty text cleanly if applicable.

## Required DOM IDs (strictly shared across HTML & JS)
- `#app-shell`, `#top-header`, `#btn-drawer-toggle`, `#btn-drawer-close`, `#drawer-backdrop`, `#side-drawer`
- `#proxy-status-dot`, `#proxy-status-text`, `#header-char-name`, `#header-model-badge`
- `#chat-viewport`, `#chat-messages`, `#scroll-bottom-btn`
- `#composer-form`, `#composer-input`, `#btn-send`, `#btn-stop`, `#btn-ooc-toggle`, `#quick-inserts`
- `#drawer-tabs`, `#tab-panel-character`, `#tab-panel-memory`, `#tab-panel-sessions`, `#tab-panel-settings`
- `#toast-container`, `#new-char-modal`
