(function () {
  'use strict';

  let config = {
    onReroll: null,
    onContinue: null,
    onSwipeChange: null,
    onEditSave: null,
    onDeleteFrom: null
  };

  let userHasScrolledUp = false;
  const SCROLL_THRESHOLD = 140;

  let viewport = null;
  let messagesList = null;
  let scrollBtn = null;

  function setupListeners() {
    viewport = document.getElementById('chat-viewport');
    messagesList = document.getElementById('chat-messages');
    scrollBtn = document.getElementById('scroll-bottom-btn');
    if (!viewport || !messagesList) return;

    viewport.addEventListener('scroll', () => {
      const isNearBottom = viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < SCROLL_THRESHOLD;
      userHasScrolledUp = !isNearBottom;
      if (scrollBtn) {
        scrollBtn.classList.toggle('is-visible', !isNearBottom);
      }
    });

    if (scrollBtn) {
      scrollBtn.addEventListener('click', () => scrollToBottom(true));
    }

    messagesList.addEventListener('click', handleActionClick);
  }

  function handleActionClick(e) {
    const target = e.target.closest('[data-action]');
    if (!target) return;

    const action = target.getAttribute('data-action');
    const row = target.closest('.msg-row');
    if (!row) return;
    const msgId = row.getAttribute('data-id');

    switch (action) {
      case 'reroll':
        if (config.onReroll) config.onReroll();
        break;
      case 'continue':
        if (config.onContinue) config.onContinue();
        break;
      case 'prev-swipe':
        if (config.onSwipeChange) config.onSwipeChange(msgId, -1);
        break;
      case 'next-swipe':
        if (config.onSwipeChange) config.onSwipeChange(msgId, 1);
        break;
      case 'edit':
        RPState.set({ ui: { editingMessageId: msgId } });
        render(RPState.get());
        break;
      case 'edit-cancel':
        RPState.set({ ui: { editingMessageId: null } });
        render(RPState.get());
        break;
      case 'edit-save': {
        const textarea = row.querySelector('.msg-edit-textarea');
        if (textarea && config.onEditSave) {
          RPState.set({ ui: { editingMessageId: null } });
          config.onEditSave(msgId, textarea.value);
        }
        break;
      }
      case 'copy':
        copyMessage(msgId);
        break;
      case 'delete':
        if (config.onDeleteFrom) config.onDeleteFrom(msgId);
        break;
    }
  }

  function copyMessage(msgId) {
    const state = RPState.get();
    const session = state.activeSession;
    if (!session) return;
    const msg = session.messages.find(m => m.id === msgId);
    if (!msg) return;
    const text = (msg.swipes && msg.swipes[msg.active_swipe]) || '';
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => {
        RPState.showToast('Скопировано', 'ok');
      }).catch(() => RPState.showToast('Не удалось скопировать', 'err'));
    }
  }

  function scrollToBottom(force = false) {
    if (!viewport) return;
    if (force || !userHasScrolledUp) {
      viewport.scrollTo({ top: viewport.scrollHeight, behavior: force ? 'smooth' : 'auto' });
    }
  }

  function formatTime(ts) {
    if (!ts) return '';
    try {
      const d = new Date(ts * 1000);
      return d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    } catch {
      return '';
    }
  }

  function escapeAttr(str) {
    return String(str || '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  function render(state) {
    if (!messagesList) return;
    const session = state && state.activeSession;
    const char = RPState.getActiveCharacter();
    const userName = (state && state.settings && state.settings.user_name) || 'Гость';

    if (!session || !Array.isArray(session.messages) || session.messages.length === 0) {
      messagesList.innerHTML = '<div class="chat-empty">Двери Этажа Искусств открыты...</div>';
      return;
    }

    const streaming = state.streaming || {};
    const editingId = state.ui && state.ui.editingMessageId;

    const html = session.messages.map((msg, index) => {
      const isAssistant = msg.role === 'assistant';
      const isActiveStreaming = Boolean(streaming.active && streaming.messageId === msg.id);
      const isEditing = editingId === msg.id;
      const isLast = index === session.messages.length - 1;
      const isGreeting = index === 0 && isAssistant;
      const swipes = Array.isArray(msg.swipes) ? msg.swipes : [''];
      const activeSwipe = Math.min(Math.max(0, msg.active_swipe || 0), swipes.length - 1);
      const rawText = isActiveStreaming ? (streaming.text || '') : (swipes[activeSwipe] || '');

      let bodyContent = '';
      if (isEditing) {
        bodyContent = `
          <div class="msg-edit-box">
            <textarea class="msg-edit-textarea">${window.RPFormatter.escapeHtml(rawText)}</textarea>
            <div class="msg-edit-actions">
              <button type="button" class="btn btn-primary btn-edit-save" data-action="edit-save">Сохранить</button>
              <button type="button" class="btn btn-ghost btn-edit-cancel" data-action="edit-cancel">Отмена</button>
            </div>
          </div>`;
      } else if (isActiveStreaming && !rawText) {
        bodyContent = '<div class="thinking-dots" aria-label="Нетцах думает"><span></span><span></span><span></span></div>';
      } else {
        bodyContent = window.RPFormatter.renderRP(rawText, { streaming: isActiveStreaming });
      }

      const name = isAssistant ? (char ? char.name : 'Нетцах') : userName;
      const avatar = isAssistant ? (char && char.avatar ? char.avatar : '/assets/netzach.jpg') : '';
      const roleClass = msg.is_ooc ? 'msg-ooc' : (isAssistant ? 'msg-assistant' : 'msg-user');

      return `
        <article class="msg-row ${roleClass} ${isActiveStreaming ? 'is-streaming' : ''}" data-id="${escapeAttr(msg.id)}">
          ${isAssistant ? `<div class="msg-avatar-col"><img class="msg-avatar" src="${escapeAttr(avatar)}" alt="${escapeAttr(name)}"></div>` : ''}
          <div class="msg-main-col">
            <div class="msg-header">
              <div class="msg-meta-left">
                <span class="msg-author">${window.RPFormatter.escapeHtml(name)}</span>
                ${msg.is_ooc ? '<span class="ooc-badge">OOC</span>' : ''}
              </div>
              <span class="msg-time">${formatTime(msg.created_at)}</span>
            </div>
            <div class="msg-body">${bodyContent}</div>
            ${!isActiveStreaming && !isEditing ? `
              <div class="msg-actions">
                ${isAssistant && swipes.length > 1 ? `
                  <div class="swipe-pager">
                    <button type="button" class="msg-action-btn" data-action="prev-swipe" title="Предыдущий вариант">◀</button>
                    <span class="swipe-count">${activeSwipe + 1} / ${swipes.length}</span>
                    <button type="button" class="msg-action-btn" data-action="next-swipe" title="Следующий вариант">▶</button>
                  </div>
                ` : ''}
                ${isAssistant && isLast && !isGreeting ? `
                  <button type="button" class="msg-action-btn" data-action="reroll" title="Новый вариант (свайп)">↻ Вариант</button>
                  <button type="button" class="msg-action-btn" data-action="continue" title="Продолжить ответ">➜ Далее</button>
                ` : ''}
                <button type="button" class="msg-action-btn" data-action="edit" title="Редактировать">✎</button>
                <button type="button" class="msg-action-btn" data-action="copy" title="Копировать">⎘</button>
                ${!isGreeting ? `<button type="button" class="msg-action-btn msg-action-danger" data-action="delete" title="Откатить до этого места">✕</button>` : ''}
              </div>
            ` : ''}
          </div>
        </article>`;
    }).join('');

    messagesList.innerHTML = html;
    scrollToBottom();
  }

  function updateStreamingBubble(messageId, text) {
    if (!messagesList) return;
    const msgEl = messagesList.querySelector(`.msg-row[data-id="${messageId}"]`);
    if (!msgEl) return;

    const bodyEl = msgEl.querySelector('.msg-body');
    if (!bodyEl) return;

    if (!text) {
      bodyEl.innerHTML = '<div class="thinking-dots" aria-label="Нетцах думает"><span></span><span></span><span></span></div>';
    } else {
      bodyEl.innerHTML = window.RPFormatter.renderRP(text, { streaming: true });
    }
    scrollToBottom();
  }

  window.RPChatView = {
    init(callbacks) {
      config = { ...config, ...callbacks };
      setupListeners();
    },
    render,
    updateStreamingBubble,
    scrollToBottom
  };
})();