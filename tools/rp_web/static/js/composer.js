(function () {
  'use strict';

  let config = { onSend: () => {}, onStop: () => {} };

  const input = document.getElementById('composer-input');
  const btnSend = document.getElementById('btn-send');
  const btnStop = document.getElementById('btn-stop');
  const btnOoc = document.getElementById('btn-ooc-toggle');
  const quickInserts = document.getElementById('quick-inserts');

  function adjustHeight() {
    input.style.height = 'auto';
    input.style.height = (input.scrollHeight) + 'px';
  }

  function insertTag(open, close) {
    const start = input.selectionStart;
    const end = input.selectionEnd;
    const text = input.value;
    const selected = text.substring(start, end);
    const before = text.substring(0, start);
    const after = text.substring(end);

    input.value = before + open + selected + close + after;
    
    // Position cursor inside if nothing was selected, or after tag if it was
    const newPos = selected.length > 0 ? start + open.length + selected.length + close.length : start + open.length;
    input.focus();
    input.setSelectionRange(newPos, newPos);
    adjustHeight();
  }

  function handleSend() {
    const text = input.value.trim();
    if (!text || RPState.get().streaming.active) return;
    const isOoc = RPState.get().ui.oocMode;
    config.onSend(text, isOoc);
    input.value = '';
    adjustHeight();
  }

  const RPComposer = {
    init(callbacks) {
      config = { ...config, ...callbacks };

      input.addEventListener('input', adjustHeight);

      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          const isMobile = window.matchMedia('(pointer: coarse)').matches;
          // On mobile: Enter = newline. On desktop: Enter = send, Shift+Enter = newline.
          if (!isMobile && !e.shiftKey) {
            e.preventDefault();
            handleSend();
          }
        }
      });

      btnSend.addEventListener('click', (e) => {
        e.preventDefault();
        handleSend();
      });

      btnStop.addEventListener('click', (e) => {
        e.preventDefault();
        config.onStop();
      });

      btnOoc.addEventListener('click', () => {
        const mode = !RPState.get().ui.oocMode;
        RPState.set({ ui: { oocMode: mode } });
      });

      quickInserts.addEventListener('click', (e) => {
        const chip = e.target.closest('.insert-chip');
        if (!chip) return;
        const tag = chip.dataset.tag;

        if (tag === 'OOC') {
          const mode = !RPState.get().ui.oocMode;
          RPState.set({ ui: { oocMode: mode } });
        } else if (tag === 'action') {
          insertTag('*', '*');
        } else if (tag === 'dialogue') {
          insertTag('"', '"');
        } else if (tag === 'thought') {
          insertTag("'", "'");
        }
      });

      // Reactive UI updates via state subscription
      RPState.subscribe((state) => {
        // OOC UI
        if (state.ui.oocMode) {
          input.classList.add('is-ooc');
          input.placeholder = 'Режиссёрское указание [OOC]...';
          btnOoc.classList.add('active');
        } else {
          input.classList.remove('is-ooc');
          input.placeholder = 'Написать сообщение...';
          btnOoc.classList.remove('active');
        }

        // Streaming state UI
        if (state.streaming.active) {
          btnSend.style.display = 'none';
          btnStop.style.display = 'flex';
        } else {
          btnSend.style.display = 'flex';
          btnStop.style.display = 'none';
        }
      });
    },

    focus() {
      input.focus();
    }
  };

  window.RPComposer = RPComposer;
})();