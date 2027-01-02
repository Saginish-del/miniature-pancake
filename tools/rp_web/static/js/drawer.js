(function () {
  'use strict';

  let callbacks = {
    onSelectSession: null,
    onCreateSession: null,
    onResetSession: null,
    onDeleteSession: null,
    onSelectCharacter: null,
    onCheckProxy: null
  };

  let activeTab = 'character';
  let drawerOpen = false;
  let lastRenderKey = '';

  function el(id) {
    return document.getElementById(id);
  }

  function esc(str) {
    return window.RPFormatter.escapeHtml(String(str == null ? '' : str))
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function openDrawer() {
    drawerOpen = true;
    const d = el('side-drawer');
    const b = el('drawer-backdrop');
    if (d) d.classList.add('is-open');
    if (b) b.classList.add('is-open');
    renderActiveTab(true);
  }

  function closeDrawer() {
    drawerOpen = false;
    const d = el('side-drawer');
    const b = el('drawer-backdrop');
    if (d) d.classList.remove('is-open');
    if (b) b.classList.remove('is-open');
  }

  function setTab(tab) {
    activeTab = tab;
    const tabs = document.querySelectorAll('#drawer-tabs [data-tab]');
    tabs.forEach(btn => {
      btn.classList.toggle('is-active', btn.getAttribute('data-tab') === tab);
    });
    ['character', 'memory', 'sessions', 'settings'].forEach(name => {
      const panel = el('tab-panel-' + name);
      if (panel) panel.classList.toggle('is-active', name === tab);
    });
    renderActiveTab(true);
  }

  function openNewCharModal() {
    const modal = el('new-char-modal');
    if (!modal) return;
    modal.hidden = false;
    modal.classList.add('is-open');
  }

  function closeNewCharModal() {
    const modal = el('new-char-modal');
    if (!modal) return;
    modal.classList.remove('is-open');
    modal.hidden = true;
  }

  function bindGlobalEvents() {
    const toggleBtn = el('btn-drawer-toggle');
    const closeBtn = el('btn-drawer-close');
    const backdrop = el('drawer-backdrop');
    const tabsNav = el('drawer-tabs');

    if (toggleBtn) toggleBtn.addEventListener('click', () => (drawerOpen ? closeDrawer() : openDrawer()));
    if (closeBtn) closeBtn.addEventListener('click', closeDrawer);
    if (backdrop) backdrop.addEventListener('click', closeDrawer);

    if (tabsNav) {
      tabsNav.addEventListener('click', (e) => {
        const btn = e.target.closest('[data-tab]');
        if (btn) setTab(btn.getAttribute('data-tab'));
      });
    }

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        closeDrawer();
        closeNewCharModal();
      }
    });

    const modal = el('new-char-modal');
    const closeModalBtn = el('btn-close-char-modal');
    const genBtn = el('btn-gen-char');
    const manualBtn = el('btn-manual-char');

    if (closeModalBtn) closeModalBtn.addEventListener('click', closeNewCharModal);
    if (modal) {
      modal.addEventListener('click', (e) => {
        if (e.target === modal) closeNewCharModal();
      });
    }

    if (genBtn) {
      genBtn.addEventListener('click', async () => {
        const ideaEl = el('new-char-idea');
        const idea = (ideaEl && ideaEl.value.trim()) || '';
        if (!idea) {
          RPState.showToast('Напиши короткую идею персонажа', 'info');
          return;
        }
        genBtn.disabled = true;
        genBtn.textContent = 'Генерирую...';
        try {
          const generated = await RPApi.generateCharacter(idea);
          const created = await RPApi.createCharacter(generated);
          const chars = await RPApi.listCharacters();
          RPState.set({ characters: chars.characters || chars });
          closeNewCharModal();
          if (ideaEl) ideaEl.value = '';
          if (callbacks.onSelectCharacter && created && created.id) {
            await callbacks.onSelectCharacter(created.id);
          }
          RPState.showToast('Персонаж создан: ' + (created.name || ''), 'ok');
          renderActiveTab(true);
        } catch (err) {
          RPState.showToast('Ошибка генерации: ' + err.message, 'err');
        } finally {
          genBtn.disabled = false;
          genBtn.textContent = 'Сгенерировать ИИ';
        }
      });
    }

    if (manualBtn) {
      manualBtn.addEventListener('click', async () => {
        const name = (el('manual-char-name') && el('manual-char-name').value.trim()) || '';
        const persona = (el('manual-char-persona') && el('manual-char-persona').value.trim()) || '';
        const greeting = (el('manual-char-greeting') && el('manual-char-greeting').value.trim()) || '';
        if (!name) {
          RPState.showToast('Укажи имя персонажа', 'info');
          return;
        }
        try {
          const created = await RPApi.createCharacter({
            name,
            tagline: 'Свой персонаж',
            persona: persona || `${name} — персонаж ролевой игры.`,
            scenario: '',
            greeting: greeting || `*${name} смотрит на тебя.* "Ну что, начнём?"`
          });
          const chars = await RPApi.listCharacters();
          RPState.set({ characters: chars.characters || chars });
          closeNewCharModal();
          if (callbacks.onSelectCharacter && created && created.id) {
            await callbacks.onSelectCharacter(created.id);
          }
          RPState.showToast('Персонаж создан: ' + created.name, 'ok');
          renderActiveTab(true);
        } catch (err) {
          RPState.showToast('Ошибка создания: ' + err.message, 'err');
        }
      });
    }
  }

  function renderCharacterTab(state) {
    const panel = el('tab-panel-character');
    if (!panel) return;
    const char = RPState.getActiveCharacter();
    if (!char) {
      panel.innerHTML = '<p class="field-hint">Персонаж не загружен.</p>';
      return;
    }

    const chars = state.characters || [];
    const switcherHtml = chars.length > 1 ? `
      <div class="field-group">
        <label for="char-select">Выбрать персонажа</label>
        <select id="char-select">
          ${chars.map(c => `<option value="${esc(c.id)}" ${c.id === char.id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
        </select>
      </div>` : '';

    panel.innerHTML = `
      ${switcherHtml}
      <div class="field-group">
        <button type="button" id="btn-open-new-char" class="btn btn-secondary btn-block">+ Создать ещё персонажа</button>
      </div>
      <div class="field-group">
        <label for="edit-char-name">Имя</label>
        <input type="text" id="edit-char-name" value="${esc(char.name)}">
      </div>
      <div class="field-group">
        <label for="edit-char-persona">Анкета и характер</label>
        <textarea id="edit-char-persona" rows="6">${esc(char.persona)}</textarea>
      </div>
      <div class="field-group">
        <label for="edit-char-scenario">Сценарий / сеттинг</label>
        <textarea id="edit-char-scenario" rows="4">${esc(char.scenario)}</textarea>
      </div>
      <div class="field-group">
        <label for="edit-char-greeting">Первое сообщение</label>
        <textarea id="edit-char-greeting" rows="4">${esc(char.greeting)}</textarea>
      </div>
      <div class="field-group">
        <label for="edit-char-sysnote">Системный промпт (System note)</label>
        <textarea id="edit-char-sysnote" rows="6">${esc(char.system_note || '')}</textarea>
      </div>
      <button type="button" id="btn-save-char" class="btn btn-primary btn-block">Сохранить карточку</button>
    `;

    const sel = el('char-select');
    if (sel) {
      sel.addEventListener('change', () => {
        if (callbacks.onSelectCharacter) callbacks.onSelectCharacter(sel.value);
      });
    }
    const openNew = el('btn-open-new-char');
    if (openNew) openNew.addEventListener('click', openNewCharModal);

    const saveBtn = el('btn-save-char');
    if (saveBtn) {
      saveBtn.addEventListener('click', async () => {
        const updated = {
          ...char,
          name: el('edit-char-name').value.trim() || char.name,
          persona: el('edit-char-persona').value,
          scenario: el('edit-char-scenario').value,
          greeting: el('edit-char-greeting').value,
          system_note: el('edit-char-sysnote').value
        };
        try {
          const saved = await RPApi.updateCharacter(char.id, updated);
          const nextChars = (RPState.get().characters || []).map(c => (c.id === char.id ? saved : c));
          RPState.set({ characters: nextChars });
          RPState.showToast('Карточка Нетцаха сохранена', 'ok');
        } catch (err) {
          RPState.showToast('Ошибка: ' + err.message, 'err');
        }
      });
    }
  }

  function renderMemoryTab(state) {
    const panel = el('tab-panel-memory');
    if (!panel) return;
    const settings = state.settings || {};
    const session = state.activeSession;
    const memories = (session && Array.isArray(session.memories)) ? session.memories : [];

    panel.innerHTML = `
      <div class="field-group">
        <label for="persona-name-input">Твоё имя в RP ({{user}})</label>
        <input type="text" id="persona-name-input" value="${esc(settings.user_name || 'Гость')}">
      </div>
      <div class="field-group">
        <label for="persona-desc-input">Описание твоего персонажа</label>
        <textarea id="persona-desc-input" rows="3" placeholder="Внешность, оружие, особенности...">${esc(settings.user_persona || '')}</textarea>
        <div style="margin-top:0.5rem">
          <button type="button" id="btn-save-persona" class="btn btn-secondary btn-block">Сохранить персону</button>
        </div>
      </div>

      <div class="field-group">
        <label for="memory-new-input">Постоянная память сюжета</label>
        <div style="display:flex;gap:0.4rem;">
          <input type="text" id="memory-new-input" placeholder="Факт, который Нетцах должен помнить...">
          <button type="button" id="btn-add-memory" class="btn btn-primary">+</button>
        </div>
        <p class="field-hint">Эти факты всегда добавляются в системный контекст.</p>
      </div>

      <div class="memory-list">
        ${memories.length === 0
          ? '<p class="field-hint">Закреплённых фактов пока нет.</p>'
          : memories.map((m, idx) => `
              <div class="memory-item">
                <span>${esc(m)}</span>
                <button type="button" class="btn btn-ghost btn-sm" data-del-mem="${idx}" title="Удалить">✕</button>
              </div>`).join('')}
      </div>
    `;

    const savePersonaBtn = el('btn-save-persona');
    if (savePersonaBtn) {
      savePersonaBtn.addEventListener('click', async () => {
        const user_name = el('persona-name-input').value.trim() || 'Гость';
        const user_persona = el('persona-desc-input').value.trim();
        try {
          const saved = await RPApi.updateSettings({ user_name, user_persona });
          RPState.set({ settings: saved });
          RPState.showToast('Персона сохранена', 'ok');
        } catch (err) {
          RPState.showToast('Ошибка: ' + err.message, 'err');
        }
      });
    }

    const addMemBtn = el('btn-add-memory');
    const memInput = el('memory-new-input');
    const addMemory = async () => {
      if (!session || !memInput) return;
      const fact = memInput.value.trim();
      if (!fact) return;
      const nextMemories = [...memories, fact];
      try {
        const updated = await RPApi.updateSession(session.id, { memories: nextMemories });
        RPState.set({ activeSession: updated });
        renderMemoryTab(RPState.get());
        RPState.showToast('Факт добавлен в память', 'ok');
      } catch (err) {
        RPState.showToast('Ошибка: ' + err.message, 'err');
      }
    };
    if (addMemBtn) addMemBtn.addEventListener('click', addMemory);
    if (memInput) {
      memInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          addMemory();
        }
      });
    }

    panel.querySelectorAll('[data-del-mem]').forEach(btn => {
      btn.addEventListener('click', async () => {
        if (!session) return;
        const idx = Number(btn.getAttribute('data-del-mem'));
        const nextMemories = memories.filter((_, i) => i !== idx);
        try {
          const updated = await RPApi.updateSession(session.id, { memories: nextMemories });
          RPState.set({ activeSession: updated });
          renderMemoryTab(RPState.get());
        } catch (err) {
          RPState.showToast('Ошибка: ' + err.message, 'err');
        }
      });
    });
  }

  function renderSessionsTab(state) {
    const panel = el('tab-panel-sessions');
    if (!panel) return;
    const active = state.activeSession;
    const sessions = state.sessions || [];

    panel.innerHTML = `
      <div class="field-group" style="display:flex;flex-direction:column;gap:0.5rem;">
        <button type="button" id="btn-new-session" class="btn btn-primary btn-block">+ Новая ветка чата</button>
        <div style="display:flex;gap:0.5rem;">
          <button type="button" id="btn-reset-session" class="btn btn-danger" style="flex:1">Сбросить чат</button>
          ${active ? `<a class="btn btn-secondary" href="${esc(RPApi.exportSessionUrl(active.id, 'txt'))}" download>TXT</a>` : ''}
          ${active ? `<a class="btn btn-secondary" href="${esc(RPApi.exportSessionUrl(active.id, 'json'))}" download>JSON</a>` : ''}
        </div>
      </div>

      <div class="session-list">
        ${sessions.map(s => `
          <div class="session-item ${active && active.id === s.id ? 'is-active' : ''}" data-sess-id="${esc(s.id)}">
            <div class="session-info">
              <div class="session-title">${esc(s.title || s.id)}</div>
              <div class="session-meta">${s.message_count || (s.messages ? s.messages.length : 1)} сообщ.</div>
            </div>
            <div class="session-actions">
              <button type="button" class="btn btn-ghost btn-sm" data-del-sess="${esc(s.id)}" title="Удалить">✕</button>
            </div>
          </div>
        `).join('')}
      </div>
    `;

    const newBtn = el('btn-new-session');
    if (newBtn) newBtn.addEventListener('click', () => {
      if (callbacks.onCreateSession) callbacks.onCreateSession();
      closeDrawer();
    });

    const resetBtn = el('btn-reset-session');
    if (resetBtn) resetBtn.addEventListener('click', () => {
      if (window.confirm('Сбросить текущий чат к первому сообщению Нетцаха?')) {
        if (callbacks.onResetSession) callbacks.onResetSession();
        closeDrawer();
      }
    });

    panel.querySelectorAll('.session-item').forEach(item => {
      item.addEventListener('click', (e) => {
        if (e.target.closest('[data-del-sess]')) return;
        const sid = item.getAttribute('data-sess-id');
        if (callbacks.onSelectSession) callbacks.onSelectSession(sid);
        closeDrawer();
      });
    });

    panel.querySelectorAll('[data-del-sess]').forEach(btn => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const sid = btn.getAttribute('data-del-sess');
        if (window.confirm('Удалить эту сессию?')) {
          if (callbacks.onDeleteSession) callbacks.onDeleteSession(sid);
        }
      });
    });
  }

  function renderSettingsTab(state) {
    const panel = el('tab-panel-settings');
    if (!panel) return;
    const s = state.settings || {};
    const models = state.models || [];
    const currentModel = s.model || 'gemini-3.5-flash-lite';
    const temp = s.temperature != null ? s.temperature : 0.95;
    const maxTokens = s.max_tokens != null ? s.max_tokens : 2048;
    const ctxLimit = s.context_limit != null ? s.context_limit : 44;
    const fontSize = s.font_size != null ? s.font_size : 16;
    const showThoughts = s.show_thoughts !== false;

    panel.innerHTML = `
      <div class="field-group">
        <label for="opt-model-select">Модель Gemini</label>
        <select id="opt-model-select">
          ${models.map(m => `<option value="${esc(m.id)}" ${m.id === currentModel ? 'selected' : ''}>${esc(m.label || m.id)} — ${esc(m.note || '')}</option>`).join('')}
          ${!models.some(m => m.id === currentModel) ? `<option value="${esc(currentModel)}" selected>${esc(currentModel)}</option>` : ''}
        </select>
      </div>
      <div class="field-group">
        <label for="opt-model-custom">Или своя модель вручную</label>
        <input type="text" id="opt-model-custom" value="${esc(currentModel)}" placeholder="gemini-3.5-flash-lite">
      </div>
      <div class="field-group">
        <label for="opt-temp">Температура: <strong id="opt-temp-val">${temp}</strong></label>
        <input type="range" id="opt-temp" min="0" max="2" step="0.05" value="${temp}">
      </div>
      <div class="field-group">
        <label for="opt-tokens">Макс. токенов ответа: <strong id="opt-tokens-val">${maxTokens}</strong></label>
        <input type="range" id="opt-tokens" min="256" max="4096" step="128" value="${maxTokens}">
      </div>
      <div class="field-group">
        <label for="opt-ctx">Окно контекста (сообщений): <strong id="opt-ctx-val">${ctxLimit}</strong></label>
        <input type="range" id="opt-ctx" min="10" max="80" step="2" value="${ctxLimit}">
      </div>
      <div class="field-group">
        <label for="opt-font">Размер шрифта RP: <strong id="opt-font-val">${fontSize}px</strong></label>
        <input type="range" id="opt-font" min="13" max="22" step="1" value="${fontSize}">
      </div>
      <div class="field-group">
        <label style="display:flex;align-items:center;gap:0.5rem;cursor:pointer;">
          <input type="checkbox" id="opt-thoughts" ${showThoughts ? 'checked' : ''}>
          <span>Показывать внутренние мысли ('...')</span>
        </label>
      </div>
      <div class="field-group">
        <label for="opt-proxy-url">URL прокси</label>
        <input type="text" id="opt-proxy-url" value="${esc(s.proxy_url || 'http://127.0.0.1:4000')}">
      </div>
      <div class="field-group">
        <label for="opt-proxy-token">Токен прокси</label>
        <input type="password" id="opt-proxy-token" value="${esc(s.proxy_token || 'janitor123')}">
      </div>
      <div style="display:flex;gap:0.5rem;">
        <button type="button" id="btn-save-settings" class="btn btn-primary" style="flex:1">Сохранить</button>
        <button type="button" id="btn-check-proxy" class="btn btn-secondary">Проверить</button>
      </div>
    `;

    const modelSelect = el('opt-model-select');
    const modelCustom = el('opt-model-custom');
    modelSelect.addEventListener('change', () => {
      modelCustom.value = modelSelect.value;
    });

    const tempInput = el('opt-temp');
    tempInput.addEventListener('input', () => { el('opt-temp-val').textContent = tempInput.value; });

    const tokInput = el('opt-tokens');
    tokInput.addEventListener('input', () => { el('opt-tokens-val').textContent = tokInput.value; });

    const ctxInput = el('opt-ctx');
    ctxInput.addEventListener('input', () => { el('opt-ctx-val').textContent = ctxInput.value; });

    const fontInput = el('opt-font');
    fontInput.addEventListener('input', () => {
      el('opt-font-val').textContent = fontInput.value + 'px';
      document.documentElement.style.setProperty('--rp-font-size', fontInput.value + 'px');
    });

    const thoughtsCb = el('opt-thoughts');
    thoughtsCb.addEventListener('change', () => {
      document.body.classList.toggle('hide-thoughts', !thoughtsCb.checked);
    });

    el('btn-save-settings').addEventListener('click', async () => {
      const patch = {
        model: modelCustom.value.trim() || modelSelect.value,
        temperature: parseFloat(tempInput.value),
        max_tokens: parseInt(tokInput.value, 10),
        context_limit: parseInt(ctxInput.value, 10),
        font_size: parseInt(fontInput.value, 10),
        show_thoughts: Boolean(thoughtsCb.checked),
        proxy_url: el('opt-proxy-url').value.trim() || 'http://127.0.0.1:4000',
        proxy_token: el('opt-proxy-token').value
      };
      try {
        const saved = await RPApi.updateSettings(patch);
        RPState.set({ settings: saved });
        RPState.showToast('Настройки сохранены', 'ok');
      } catch (err) {
        RPState.showToast('Ошибка: ' + err.message, 'err');
      }
    });

    el('btn-check-proxy').addEventListener('click', async () => {
      if (callbacks.onCheckProxy) {
        const res = await callbacks.onCheckProxy();
        if (res && res.ok) {
          RPState.showToast('Прокси в сети и отвечает!', 'ok');
        } else {
          RPState.showToast('Прокси не отвечает', 'err');
        }
      }
    });
  }

  function renderActiveTab(force = false) {
    const state = RPState.get();
    const key = JSON.stringify({
      tab: activeTab,
      charId: state.activeCharId,
      charCount: (state.characters || []).length,
      sessId: state.activeSession && state.activeSession.id,
      sessCount: (state.sessions || []).length,
      memCount: state.activeSession && state.activeSession.memories ? state.activeSession.memories.length : 0
    });
    if (!force && key === lastRenderKey) return;
    lastRenderKey = key;

    if (activeTab === 'character') renderCharacterTab(state);
    else if (activeTab === 'memory') renderMemoryTab(state);
    else if (activeTab === 'sessions') renderSessionsTab(state);
    else if (activeTab === 'settings') renderSettingsTab(state);
  }

  window.RPDrawer = {
    init(cbs) {
      callbacks = { ...callbacks, ...(cbs || {}) };
      bindGlobalEvents();
      setTab('character');
      RPState.subscribe((state) => {
        if (state.streaming && state.streaming.active) return;
        renderActiveTab(false);
      });
    },
    open: openDrawer,
    close: closeDrawer,
    renderActiveTab
  };
})();
