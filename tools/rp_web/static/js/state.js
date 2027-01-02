(function () {
  let state = {
    settings: {},
    characters: [],
    activeCharId: 'netzach_lor',
    sessions: [],
    activeSession: null,
    models: [],
    proxy: { ok: false, keys: null, url: '' },
    streaming: { active: false, messageId: null, text: '', abortController: null },
    ui: { drawerOpen: false, activeTab: 'character', oocMode: false, editingMessageId: null }
  };

  const listeners = new Set();

  function notify() {
    for (const listener of listeners) {
      try {
        listener(state);
      } catch (e) {
        console.error('Error in state listener:', e);
      }
    }
  }

  const RPState = {
    get() {
      return state;
    },

    set(patch) {
      for (const key of Object.keys(patch)) {
        if (patch[key] && typeof patch[key] === 'object' && !Array.isArray(patch[key]) && state[key] && typeof state[key] === 'object' && !Array.isArray(state[key])) {
          state[key] = { ...state[key], ...patch[key] };
        } else {
          state[key] = patch[key];
        }
      }
      notify();
    },

    update(fn) {
      const nextState = fn(state);
      if (nextState !== undefined) {
        state = nextState;
      } else {
        state = { ...state };
      }
      notify();
    },

    subscribe(listener) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },

    getActiveCharacter() {
      return state.characters.find(c => c.id === state.activeCharId) || null;
    },

    getActiveSession() {
      return state.activeSession;
    },

    showToast(message, type = 'info') {
      let container = document.getElementById('toast-container');
      if (!container) {
        container = document.createElement('div');
        container.id = 'toast-container';
        document.body.appendChild(container);
      }

      const toast = document.createElement('div');
      toast.className = `toast toast-${type}`;
      toast.textContent = message;
      container.appendChild(toast);

      setTimeout(() => {
        toast.classList.add('show');
      }, 10);

      setTimeout(() => {
        toast.classList.remove('show');
        setTimeout(() => {
          if (toast.parentNode) {
            toast.parentNode.removeChild(toast);
          }
        }, 300);
      }, 3200);
    }
  };

  window.RPState = RPState;
})();
