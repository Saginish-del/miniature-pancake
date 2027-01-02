(function () {
  'use strict';

  let streamAbortController = null;

  async function bootstrap() {
    try {
      const data = await RPApi.bootstrap();
      RPState.set({
        settings: data.settings || {},
        characters: data.characters || [],
        activeCharId: data.active_char_id || 'netzach_lor',
        sessions: data.sessions || [],
        activeSession: data.active_session || null,
        models: data.models || [],
        proxy: data.proxy || { ok: false }
      });

      applyThemeSettings(data.settings || {});

      RPChatView.init({
        onSwipeChange: handleSwipeChange,
        onEditSave: handleEditSave,
        onDeleteFrom: handleDeleteFrom,
        onReroll: rerollMessage,
        onContinue: continueMessage
      });

      if (window.RPDrawer && typeof RPDrawer.init === 'function') {
        RPDrawer.init({
          onSelectSession: handleSelectSession,
          onCreateSession: handleCreateSession,
          onResetSession: handleResetSession,
          onDeleteSession: handleDeleteSession,
          onSelectCharacter: handleSelectCharacter,
          onCheckProxy: checkProxyNow
        });
      }

      RPComposer.init({
        onSend: sendMessage,
        onStop: stopStreaming
      });

      renderAll();
      RPChatView.scrollToBottom(true);
    } catch (err) {
      console.error('Bootstrap failed:', err);
      RPState.showToast('Ошибка загрузки: ' + err.message, 'err');
    }
  }

  function applyThemeSettings(settings) {
    if (!settings) return;
    if (settings.font_size) {
      document.documentElement.style.setProperty('--rp-font-size', settings.font_size + 'px');
    }
    const hideThoughts = settings.show_thoughts === false || settings.hide_thoughts === true;
    document.body.classList.toggle('hide-thoughts', hideThoughts);
  }

  function renderHeader(state) {
    const activeChar = RPState.getActiveCharacter();
    const nameEl = document.getElementById('header-char-name');
    const avatarEl = document.getElementById('header-avatar-img');
    const drawerName = document.getElementById('drawer-char-name');
    const drawerSub = document.getElementById('drawer-char-subtitle');
    const drawerAvatar = document.getElementById('drawer-char-avatar');
    const modelEl = document.getElementById('header-model-badge');
    const dot = document.getElementById('proxy-status-dot');
    const text = document.getElementById('proxy-status-text');

    if (nameEl) nameEl.textContent = activeChar ? activeChar.name : 'Нетцах';
    if (avatarEl && activeChar && activeChar.avatar) avatarEl.src = activeChar.avatar;
    if (drawerName) drawerName.textContent = activeChar ? activeChar.name : 'Нетцах';
    if (drawerSub) drawerSub.textContent = (activeChar && (activeChar.title || activeChar.tagline)) || 'Покровитель Этажа Искусств';
    if (drawerAvatar && activeChar && activeChar.avatar) drawerAvatar.src = activeChar.avatar;
    if (modelEl) modelEl.textContent = (state.settings && state.settings.model) || 'gemini-3.5-flash-lite';

    if (dot && text) {
      const ok = Boolean(state.proxy && state.proxy.ok);
      dot.className = ok ? 'is-ok' : 'is-err';
      if (ok && state.proxy.keys && typeof state.proxy.keys.ready === 'number') {
        text.textContent = `${state.proxy.keys.ready}/${state.proxy.keys.total} ключей`;
      } else {
        text.textContent = ok ? 'Прокси: OK' : 'Прокси: Offline';
      }
    }
  }

  function renderAll() {
    const state = RPState.get();
    applyThemeSettings(state.settings);
    renderHeader(state);
    RPChatView.render(state);
  }

  async function sendMessage(text, isOoc) {
    const state = RPState.get();
    if (!state.activeSession || state.streaming.active) return;

    const now = Math.floor(Date.now() / 1000);
    const tempUserId = 'tmp_user_' + Date.now();
    const tempBotId = 'tmp_bot_' + Date.now();
    const nextMessages = [
      ...state.activeSession.messages,
      { id: tempUserId, role: 'user', swipes: [text], active_swipe: 0, is_ooc: Boolean(isOoc), created_at: now },
      { id: tempBotId, role: 'assistant', swipes: [''], active_swipe: 0, is_ooc: false, created_at: now }
    ];

    RPState.set({
      activeSession: { ...state.activeSession, messages: nextMessages },
      streaming: { active: true, text: '', messageId: tempBotId, abortController: null }
    });
    renderAll();
    RPChatView.scrollToBottom(true);

    await handleStreaming(
      { session_id: state.activeSession.id, mode: 'send', content: text, is_ooc: Boolean(isOoc) },
      tempBotId
    );
  }

  async function rerollMessage() {
    const state = RPState.get();
    if (!state.activeSession || state.streaming.active) return;
    const msgs = state.activeSession.messages;
    const last = msgs[msgs.length - 1];
    if (!last || last.role !== 'assistant') return;

    RPState.set({ streaming: { active: true, text: '', messageId: last.id, abortController: null } });
    renderAll();

    await handleStreaming({ session_id: state.activeSession.id, mode: 'reroll' }, last.id);
  }

  async function continueMessage() {
    const state = RPState.get();
    if (!state.activeSession || state.streaming.active) return;
    const msgs = state.activeSession.messages;
    const last = msgs[msgs.length - 1];
    if (!last || last.role !== 'assistant') return;

    const existing = (last.swipes && last.swipes[last.active_swipe]) || '';
    RPState.set({ streaming: { active: true, text: existing, messageId: last.id, abortController: null } });
    renderAll();

    await handleStreaming({ session_id: state.activeSession.id, mode: 'continue' }, last.id, existing);
  }

  function stopStreaming() {
    if (streamAbortController) {
      streamAbortController.abort();
      streamAbortController = null;
    }
  }

  async function handleStreaming(payload, placeholderMsgId, initialText = '') {
    streamAbortController = new AbortController();
    let currentMsgId = placeholderMsgId;
    let accumulated = initialText;

    RPState.set({
      streaming: { active: true, text: accumulated, messageId: currentMsgId, abortController: streamAbortController }
    });

    try {
      await RPApi.streamChat(
        payload,
        {
          onStart: (data) => {
            if (data && data.message_id && data.message_id !== currentMsgId) {
              const sess = RPState.getActiveSession();
              if (sess) {
                const updatedMsgs = sess.messages.map(m =>
                  m.id === currentMsgId ? { ...m, id: data.message_id } : m
                );
                currentMsgId = data.message_id;
                RPState.set({
                  activeSession: { ...sess, messages: updatedMsgs },
                  streaming: { active: true, messageId: currentMsgId, text: accumulated }
                });
                RPChatView.render(RPState.get());
              }
            }
          },
          onToken: (data) => {
            const piece = (data && data.text) || '';
            if (!piece) return;
            accumulated += piece;
            RPState.get().streaming.text = accumulated;
            RPChatView.updateStreamingBubble(currentMsgId, accumulated);
          },
          onDone: async (data, aborted) => {
            streamAbortController = null;
            if (data && data.session) {
              RPState.set({
                activeSession: data.session,
                streaming: { active: false, text: '', messageId: null, abortController: null }
              });
            } else if (aborted) {
              RPState.set({ streaming: { active: false, text: '', messageId: null, abortController: null } });
              try {
                const fresh = await RPApi.getSession(payload.session_id);
                if (fresh) RPState.set({ activeSession: fresh });
              } catch {}
              RPState.showToast('Генерация остановлена', 'info');
            } else {
              RPState.set({ streaming: { active: false, text: '', messageId: null, abortController: null } });
            }
            refreshSessionsList();
            renderAll();
          },
          onError: async (msg) => {
            streamAbortController = null;
            RPState.set({ streaming: { active: false, text: '', messageId: null, abortController: null } });
            RPState.showToast(msg || 'Ошибка генерации', 'err');
            try {
              const fresh = await RPApi.getSession(payload.session_id);
              if (fresh) RPState.set({ activeSession: fresh });
            } catch {}
            renderAll();
          }
        },
        streamAbortController.signal
      );
    } catch (e) {
      streamAbortController = null;
      RPState.set({ streaming: { active: false, text: '', messageId: null, abortController: null } });
      if (e.name !== 'AbortError') {
        RPState.showToast(e.message || 'Ошибка соединения', 'err');
      }
      renderAll();
    }
  }

  async function refreshSessionsList() {
    try {
      const res = await RPApi.listSessions(RPState.get().activeCharId);
      if (res && Array.isArray(res.sessions)) {
        RPState.set({ sessions: res.sessions });
      }
    } catch {}
  }

  async function handleSwipeChange(msgId, delta) {
    const session = RPState.getActiveSession();
    if (!session) return;
    const msg = session.messages.find(m => m.id === msgId);
    if (!msg || !Array.isArray(msg.swipes) || msg.swipes.length <= 1) return;

    let nextIndex = (msg.active_swipe || 0) + delta;
    if (nextIndex < 0) nextIndex = msg.swipes.length - 1;
    if (nextIndex >= msg.swipes.length) nextIndex = 0;

    msg.active_swipe = nextIndex;
    RPState.set({ activeSession: { ...session } });
    renderAll();

    try {
      await RPApi.updateSession(session.id, { messages: session.messages });
    } catch {
      RPState.showToast('Ошибка сохранения свайпа', 'err');
    }
  }

  async function handleEditSave(msgId, newText) {
    const session = RPState.getActiveSession();
    if (!session) return;
    const msg = session.messages.find(m => m.id === msgId);
    if (!msg) return;

    msg.swipes[msg.active_swipe || 0] = newText;
    RPState.set({ activeSession: { ...session } });
    renderAll();

    try {
      await RPApi.updateSession(session.id, { messages: session.messages });
      RPState.showToast('Изменения сохранены', 'ok');
    } catch {
      RPState.showToast('Ошибка сохранения', 'err');
    }
  }

  async function handleDeleteFrom(msgId) {
    const session = RPState.getActiveSession();
    if (!session) return;
    const idx = session.messages.findIndex(m => m.id === msgId);
    if (idx <= 0) return;

    session.messages = session.messages.slice(0, idx);
    RPState.set({ activeSession: { ...session } });
    renderAll();

    try {
      await RPApi.updateSession(session.id, { messages: session.messages });
      RPState.showToast('Чат откачен', 'info');
    } catch {
      RPState.showToast('Ошибка удаления', 'err');
    }
  }

  async function handleSelectSession(sessId) {
    try {
      const sess = await RPApi.getSession(sessId);
      RPState.set({ activeSession: sess });
      renderAll();
      RPChatView.scrollToBottom(true);
    } catch (e) {
      RPState.showToast(e.message, 'err');
    }
  }

  async function handleCreateSession() {
    try {
      const charId = RPState.get().activeCharId;
      const sess = await RPApi.createSession(charId);
      RPState.set({ activeSession: sess });
      await refreshSessionsList();
      renderAll();
      RPState.showToast('Создана новая сессия', 'ok');
    } catch (e) {
      RPState.showToast(e.message, 'err');
    }
  }

  async function handleResetSession() {
    const sess = RPState.getActiveSession();
    if (!sess) return;
    try {
      const reset = await RPApi.resetSession(sess.id);
      RPState.set({ activeSession: reset });
      await refreshSessionsList();
      renderAll();
      RPState.showToast('Чат сброшен к началу', 'info');
    } catch (e) {
      RPState.showToast(e.message, 'err');
    }
  }

  async function handleDeleteSession(sessId) {
    try {
      await RPApi.deleteSession(sessId);
      const charId = RPState.get().activeCharId;
      const list = await RPApi.listSessions(charId);
      let nextSess = null;
      if (list.sessions && list.sessions.length > 0) {
        nextSess = await RPApi.getSession(list.sessions[0].id);
      } else {
        nextSess = await RPApi.createSession(charId);
      }
      RPState.set({ sessions: list.sessions || [nextSess], activeSession: nextSess });
      await refreshSessionsList();
      renderAll();
      RPState.showToast('Сессия удалена', 'info');
    } catch (e) {
      RPState.showToast(e.message, 'err');
    }
  }

  async function handleSelectCharacter(charId) {
    try {
      const list = await RPApi.listSessions(charId);
      let activeSess = null;
      if (list.sessions && list.sessions.length > 0) {
        activeSess = await RPApi.getSession(list.sessions[0].id);
      } else {
        activeSess = await RPApi.createSession(charId);
      }
      RPState.set({
        activeCharId: charId,
        sessions: list.sessions || [],
        activeSession: activeSess
      });
      await refreshSessionsList();
      renderAll();
      RPChatView.scrollToBottom(true);
    } catch (e) {
      RPState.showToast(e.message, 'err');
    }
  }

  async function checkProxyNow() {
    try {
      const health = await RPApi.health();
      RPState.set({ proxy: health.proxy, models: health.models || RPState.get().models });
      renderHeader(RPState.get());
      return health.proxy;
    } catch {
      RPState.set({ proxy: { ok: false } });
      renderHeader(RPState.get());
      return { ok: false };
    }
  }

  setInterval(checkProxyNow, 25000);

  RPState.subscribe((state) => {
    applyThemeSettings(state.settings);
    renderHeader(state);
  });

  document.addEventListener('DOMContentLoaded', bootstrap);
})();