/**
 * RPFormatter: A high-performance, state-aware parser for Roleplay rich text.
 * Supports **bold**, *action*, 'thoughts', and "dialogue" (including «...»).
 * Ensures 100% XSS safety and handles partial streaming chunks gracefully.
 */
window.RPFormatter = (function() {
    /**
     * Escapes standard HTML special characters.
     * Note: Quotes are handled separately within the token parser for logic reasons.
     */
    function escapeHtml(unsafe) {
        if (!unsafe) return "";
        return unsafe
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;");
    }

    /**
     * Character-by-character parser that applies RP styles using a stack-based state machine.
     */
    function _parseTokens(text, isStreaming) {
        let result = "";
        let i = 0;
        const stack = [];

        // Helper for contractions like don't or it's (RU/EN supported via Unicode property)
        const isLetterOrDigit = (c) => {
            if (!c) return false;
            return /\p{L}|\p{N}/u.test(c);
        };

        while (i < text.length) {
            const char = text[i];
            const nextChar = text[i + 1] || '';
            const prevChar = text[i - 1] || '';

            // 1. Try to close the most recent active tag
            if (stack.length > 0) {
                const top = stack[stack.length - 1];
                let closed = false;

                if (top === 'bold' && char === '*' && nextChar === '*') {
                    result += '</strong>';
                    stack.pop();
                    i += 2;
                    closed = true;
                } else if (top === 'action' && char === '*' && nextChar !== '*') {
                    result += '</em>';
                    stack.pop();
                    i += 1;
                    closed = true;
                } else if (top === 'dialogue_q' && char === '"') {
                    result += '&quot;</span>';
                    stack.pop();
                    i += 1;
                    closed = true;
                } else if (top === 'dialogue_a' && char === '»') {
                    result += '»</span>';
                    stack.pop();
                    i += 1;
                    closed = true;
                } else if (top === 'thought' && char === "'") {
                    // Don't close on contractions (e.g. don't)
                    if (!(isLetterOrDigit(prevChar) && isLetterOrDigit(nextChar))) {
                        result += "&#39;</span>";
                        stack.pop();
                        i += 1;
                        closed = true;
                    }
                }

                if (closed) continue;
            }

            // 2. Try to open a new tag
            if (char === '*' && nextChar === '*') {
                result += '<strong class="rp-bold">';
                stack.push('bold');
                i += 2;
            } else if (char === '*') {
                result += '<em class="rp-action">';
                stack.push('action');
                i += 1;
            } else if (char === '"') {
                result += '<span class="rp-dialogue">&quot;';
                stack.push('dialogue_q');
                i += 1;
            } else if (char === '«') {
                result += '<span class="rp-dialogue">«';
                stack.push('dialogue_a');
                i += 1;
            } else if (char === "'") {
                // Don't open on contractions
                if (!(isLetterOrDigit(prevChar) && isLetterOrDigit(nextChar))) {
                    result += '<span class="rp-thought">&#39;';
                    stack.push('thought');
                    i += 1;
                } else {
                    result += "&#39;";
                    i += 1;
                }
            } else {
                // Regular character: Escape quotes here to satisfy API contract while being safe
                if (char === '"') result += "&quot;";
                else if (char === "'") result += "&#39;";
                else result += char;
                i += 1;
            }
        }

        // 3. Handle Streaming Cursor
        if (isStreaming) {
            result += '<span class="streaming-cursor" aria-hidden="true"></span>';
        }

        // 4. Close any tags left open (for streaming or malformed text)
        while (stack.length > 0) {
            const top = stack.pop();
            if (top === 'bold') result += '</strong>';
            else if (top === 'action') result += '</em>';
            else if (top === 'dialogue_q') result += '&quot;</span>';
            else if (top === 'dialogue_a') result += '»</span>';
            else if (top === 'thought') result += "&#39;</span>";
        }

        return result;
    }

    return {
        escapeHtml: escapeHtml,

        /**
         * Renders raw text with RP formatting applied.
         * @param {string} rawText - The raw input text.
         * @param {Object} options - Formatting options.
         * @param {boolean} options.streaming - Whether the text is currently being streamed.
         * @returns {string} - Safe HTML string.
         */
        renderRP: function(rawText, { streaming = false } = {}) {
            if (!rawText) {
                return streaming ? '<p class="rp-p"><span class="streaming-cursor" aria-hidden="true"></span></p>' : '';
            }

            // Safely escape characters that break HTML structure (& < >)
            const escaped = escapeHtml(rawText);

            // Split into paragraphs by double newlines or more
            const paragraphs = escaped.split(/\n\n+/);

            const rendered = paragraphs.map((para, idx) => {
                const isLast = idx === paragraphs.length - 1;
                // Convert single newlines inside paragraph to <br>
                const textWithBr = para.replace(/\n/g, '<br>');
                // Parse tokens within the paragraph
                const formatted = _parseTokens(textWithBr, isLast && streaming);
                return `<p class="rp-p">${formatted}</p>`;
            });

            return rendered.join('');
        }
    };
})();