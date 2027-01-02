(function () {
  'use strict';

  async function request(url, options = {}) {
    const resp = await fetch(url, options);
    if (!resp.ok) {
      let msg = resp.statusText;
      try {
        const data = await resp.json();
        msg = data.message || data.error || msg;
      } catch (e) {
        // fallback to statusText or text if JSON parsing fails
      }
      throw new Error(msg);
    }
    if (resp.status === 204) {
      return null;
    }
    return resp.json();
  }

  window.RPApi = {
    async health() {
      return request('/api/health');
    },

    async bootstrap() {
      return request('/api/bootstrap');
    },

    async getSettings() {
      return request('/api/settings');
    },

    async updateSettings(patch) {
      return request('/api/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch)
      });
    },

    async listCharacters() {
      return request('/api/characters');
    },

    async createCharacter(card) {
      return request('/api/characters', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(card)
      });
    },

    async updateCharacter(charId, card) {
      return request('/api/characters/' + encodeURIComponent(charId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(card)
      });
    },

    async deleteCharacter(charId) {
      return request('/api/characters/' + encodeURIComponent(charId), {
        method: 'DELETE'
      });
    },

    async generateCharacter(idea) {
      return request('/api/characters/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ idea })
      });
    },

    async listSessions(charId) {
      const query = charId ? '?char_id=' + encodeURIComponent(charId) : '';
      return request('/api/sessions' + query);
    },

    async createSession(charId, title) {
      return request('/api/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ char_id: charId, title })
      });
    },

    async getSession(sessId) {
      return request('/api/sessions/' + encodeURIComponent(sessId));
    },

    async updateSession(sessId, patch) {
      return request('/api/sessions/' + encodeURIComponent(sessId), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch)
      });
    },

    async deleteSession(sessId) {
      return request('/api/sessions/' + encodeURIComponent(sessId), {
        method: 'DELETE'
      });
    },

    async resetSession(sessId) {
      return request('/api/sessions/' + encodeURIComponent(sessId) + '/reset', {
        method: 'POST'
      });
    },

    exportSessionUrl(sessId, fmt) {
      const format = fmt || 'txt';
      return '/api/sessions/' + encodeURIComponent(sessId) + '/export?format=' + encodeURIComponent(format);
    },

    async streamChat(payload, callbacks = {}, signal = null) {
      const { onStart, onToken, onDone, onError } = callbacks;
      try {
        const response = await fetch('/api/chat/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
          signal
        });

        if (!response.ok) {
          let errText = response.statusText;
          try {
            const errJson = await response.json();
            errText = errJson.message || errJson.error || errText;
          } catch (e) {}
          throw new Error(`HTTP ${response.status}: ${errText}`);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split('\n\n');
          buffer = lines.pop();

          for (const line of lines) {
            const trimmed = line.trim();
            if (trimmed.startsWith('data:')) {
              const jsonStr = trimmed.substring(5).trim();
              if (!jsonStr) continue;
              try {
                const data = JSON.parse(jsonStr);
                if (data.type === 'start' && onStart) {
                  onStart(data);
                } else if (data.type === 'token' && onToken) {
                  onToken(data);
                } else if (data.type === 'done' && onDone) {
                  onDone(data);
                } else if (data.type === 'error' && onError) {
                  onError(data.message || 'Stream error');
                }
              } catch (parseErr) {
                console.error('Failed to parse SSE JSON chunk:', parseErr, jsonStr);
              }
            }
          }
        }
      } catch (err) {
        if (err.name === 'AbortError') {
          if (onDone) {
            onDone(null, true);
          }
          return { aborted: true };
        }
        if (onError) {
          onError(err.message);
        } else {
          throw err;
        }
      }
    }
  };
})();
