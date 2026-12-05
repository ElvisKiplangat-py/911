document.addEventListener('DOMContentLoaded', () => {
    const chatForm = document.getElementById('chat-form');
    const chatInput = document.getElementById('chat-input');
    const chatWindow = document.getElementById('chat-window');
    const chatContainer = chatForm?.closest('.chat-container');
    const csrfToken = chatForm?.querySelector('[name="csrf_token"]')?.value || '';
    const askUrl = chatForm?.dataset.askUrl || '/ask';
    let guidedResponses = {};

    try {
        guidedResponses = JSON.parse(
            document.getElementById('support-guided-responses')?.textContent || '{}',
        );
    } catch (error) {
        console.error('Could not load support fallback answers:', error);
    }

    if (!chatForm || !chatInput || !chatWindow || !chatContainer) return;

    chatForm.addEventListener('submit', (event) => {
        event.preventDefault();
        const message = chatInput.value.trim();
        if (!message) return;
        chatInput.value = '';
        sendMessage(message);
    });

    chatContainer.addEventListener('click', (event) => {
        const button = event.target.closest('button[data-topic]');
        if (!button || button.disabled) return;
        sendMessage(button.textContent.trim(), button.dataset.topic);
    });

    async function sendMessage(message, topic = null) {
        appendMessage(message, 'user');
        setLoading(true);
        const typingIndicator = appendTypingIndicator();
        const controller = new AbortController();
        // The server gives Gemini 10 seconds. Show a local topic answer if the
        // request itself stalls beyond this deadline.
        const timeoutId = window.setTimeout(() => controller.abort(), 15000);

        try {
            const response = await fetch(askUrl, {
                method: 'POST',
                credentials: 'same-origin',
                signal: controller.signal,
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRF-Token': csrfToken,
                },
                body: JSON.stringify({ message, topic }),
            });
            const data = await response.json().catch(() => ({}));

            if (!response.ok) {
                const isInputError = response.status === 400 || response.status === 413;
                appendMessage(
                    isInputError && data.error
                        ? data.error
                        : getGuidedFallback(message, topic),
                    'bot',
                    isInputError ? [] : getLocalQuickReplies(topic || inferTopic(message)),
                    null,
                    'guided',
                );
                return;
            }

            if (data.response) {
                appendMessage(
                    data.response,
                    'bot',
                    data.quick_replies || [],
                    data.action || null,
                    data.provider || 'guided',
                );
            } else {
                appendMessage(
                    getGuidedFallback(message, topic),
                    'bot',
                    getLocalQuickReplies(topic || inferTopic(message)),
                );
            }
        } catch (error) {
            console.error('Support assistant request failed:', error);
            appendMessage(
                getGuidedFallback(message, topic),
                'bot',
                getLocalQuickReplies(topic || inferTopic(message)),
            );
        } finally {
            window.clearTimeout(timeoutId);
            typingIndicator.remove();
            setLoading(false);
        }
    }

    function getGuidedFallback(message, topic) {
        const key = topic || inferTopic(message);
        return guidedResponses[key] || guidedResponses.menu
            || 'I can help with the topics in the menu above. Choose one to see the guided steps.';
    }

    function getLocalQuickReplies(topic) {
        const followUps = {
            deposits: ['wallet', 'withdrawals', 'contact'],
            withdrawals: ['deposits', 'wallet', 'contact'],
            packages: ['wallet', 'referrals', 'contact'],
            wallet: ['deposits', 'loans', 'contact'],
            referrals: ['packages', 'wallet', 'contact'],
            loans: ['wallet', 'deposits', 'contact'],
            account: ['contact', 'deposits'],
            contact: ['deposits', 'account'],
        };
        const labels = new Map(
            Array.from(chatContainer.querySelectorAll('.support-topic-menu [data-topic]'))
                .map((button) => [button.dataset.topic, button.textContent.trim()]),
        );
        return (followUps[topic] || ['deposits', 'account', 'contact'])
            .filter((key) => labels.has(key))
            .map((key) => ({ topic: key, label: labels.get(key) }));
    }

    function inferTopic(message) {
        const normalized = message.toLowerCase();
        const terms = [
            ['deposits', ['deposit', 'recharge', 'top up', 'topup', 'paystack', 'paypal', 'm-pesa', 'mpesa']],
            ['withdrawals', ['withdraw', 'payout', 'cash out']],
            ['packages', ['package', 'task', 'pass', 'submission']],
            ['wallet', ['wallet', 'cashback', 'cash back', 'claim', 'balance', 'rewards']],
            ['referrals', ['referral', 'refer', 'invite', 'agent']],
            ['loans', ['loan', 'borrow']],
            ['account', ['login', 'log in', 'register', 'account', 'password', 'reset']],
            ['contact', ['support', 'contact', 'email', 'help']],
        ];
        const match = terms.find(([, words]) => words.some((word) => normalized.includes(word)));
        return match?.[0] || 'menu';
    }

    function appendMessage(message, sender, quickReplies = [], action = null, provider = 'guided') {
        const messageElement = document.createElement('div');
        messageElement.classList.add('message', `${sender}-message`);

        if (sender === 'bot') {
            const sourceLabel = document.createElement('span');
            sourceLabel.className = `message-provider${provider === 'gemini' ? ' is-gemini' : ''}`;
            sourceLabel.textContent = provider === 'gemini' ? 'Gemini AI' : 'Guided help';
            messageElement.appendChild(sourceLabel);
        }

        const content = document.createElement('div');
        content.className = 'message-content';
        appendFormattedText(content, message);
        messageElement.appendChild(content);

        if (action?.href && action?.label) {
            try {
                const actionUrl = new URL(action.href, window.location.origin);
                if (actionUrl.origin === window.location.origin) {
                    const link = document.createElement('a');
                    link.className = 'chat-action-link';
                    link.href = actionUrl.href;
                    link.textContent = action.label;
                    messageElement.appendChild(link);
                }
            } catch (_) {
                // Ignore malformed action links and keep the text answer visible.
            }
        }

        if (quickReplies.length) {
            const replyList = document.createElement('div');
            replyList.className = 'chat-quick-replies';
            quickReplies.forEach((reply) => {
                if (!reply?.topic || !reply?.label) return;
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'chat-quick-reply';
                button.dataset.topic = reply.topic;
                button.textContent = reply.label;
                replyList.appendChild(button);
            });
            if (replyList.childElementCount) messageElement.appendChild(replyList);
        }

        chatWindow.appendChild(messageElement);
        chatWindow.scrollTop = chatWindow.scrollHeight;
    }

    function appendTypingIndicator() {
        const indicator = document.createElement('div');
        indicator.className = 'message bot-message is-typing';
        indicator.setAttribute('role', 'status');
        indicator.setAttribute('aria-label', 'The support assistant is preparing a reply');

        const label = document.createElement('span');
        label.className = 'message-provider';
        label.textContent = 'Support assistant';
        indicator.appendChild(label);

        const content = document.createElement('div');
        content.className = 'typing-dots';
        content.setAttribute('aria-hidden', 'true');
        const statusText = document.createElement('small');
        statusText.className = 'typing-label';
        statusText.textContent = 'Thinking';
        content.appendChild(statusText);
        for (let index = 0; index < 3; index += 1) {
            const dot = document.createElement('span');
            dot.className = 'typing-dot';
            content.appendChild(dot);
        }
        indicator.appendChild(content);
        chatWindow.appendChild(indicator);
        chatWindow.scrollTop = chatWindow.scrollHeight;
        return indicator;
    }

    function appendFormattedText(container, text) {
        const lines = String(text || '').replace(/\r/g, '').split('\n');
        let paragraphLines = [];
        let activeList = null;

        const flushParagraph = () => {
            if (!paragraphLines.length) return;
            const paragraph = document.createElement('p');
            appendInlineFormatting(paragraph, paragraphLines.join(' '));
            container.appendChild(paragraph);
            paragraphLines = [];
        };

        const closeList = () => {
            activeList = null;
        };

        lines.forEach((line) => {
            const trimmed = line.trim();
            if (!trimmed) {
                flushParagraph();
                closeList();
                return;
            }

            const heading = trimmed.match(/^#{1,3}\s+(.+)$/);
            if (heading) {
                flushParagraph();
                closeList();
                const title = document.createElement('h4');
                appendInlineFormatting(title, heading[1]);
                container.appendChild(title);
                return;
            }

            const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
            const unordered = trimmed.match(/^[-*]\s+(.+)$/);
            const item = ordered || unordered;
            if (item) {
                flushParagraph();
                const tagName = ordered ? 'ol' : 'ul';
                if (!activeList || activeList.tagName.toLowerCase() !== tagName) {
                    activeList = document.createElement(tagName);
                    container.appendChild(activeList);
                }
                const listItem = document.createElement('li');
                appendInlineFormatting(listItem, item[1]);
                activeList.appendChild(listItem);
                return;
            }

            closeList();
            paragraphLines.push(trimmed);
        });

        flushParagraph();
    }

    function appendInlineFormatting(parent, text) {
        const tokenPattern = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*\n]+\*|_[^_\n]+_|\[[^\]]+\]\([^)]+\))/g;
        let cursor = 0;
        let match;

        while ((match = tokenPattern.exec(text)) !== null) {
            if (match.index > cursor) {
                parent.appendChild(document.createTextNode(text.slice(cursor, match.index)));
            }
            const token = match[0];
            let element;
            if (token.startsWith('**') || token.startsWith('__')) {
                element = document.createElement('strong');
                element.textContent = token.slice(2, -2);
            } else if (token.startsWith('`')) {
                element = document.createElement('code');
                element.textContent = token.slice(1, -1);
            } else if (token.startsWith('*') || token.startsWith('_')) {
                element = document.createElement('em');
                element.textContent = token.slice(1, -1);
            } else {
                const linkMatch = token.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
                let safeUrl;
                try {
                    const parsedUrl = new URL(linkMatch[2], window.location.origin);
                    if (parsedUrl.protocol === 'https:' || parsedUrl.origin === window.location.origin) {
                        safeUrl = parsedUrl.href;
                    }
                } catch (_) {
                    // Keep malformed or unsafe links as plain text.
                }
                if (safeUrl) {
                    element = document.createElement('a');
                    element.href = safeUrl;
                    element.target = '_blank';
                    element.rel = 'noopener noreferrer';
                    element.textContent = linkMatch[1];
                } else {
                    element = document.createTextNode(token);
                }
            }
            parent.appendChild(element);
            cursor = match.index + token.length;
        }

        if (cursor < text.length) {
            parent.appendChild(document.createTextNode(text.slice(cursor)));
        }
    }

    function setLoading(isLoading) {
        const sendButton = chatForm.querySelector('button[type="submit"]');
        if (sendButton) {
            sendButton.disabled = isLoading;
            sendButton.textContent = isLoading ? 'Thinking…' : 'Send';
        }
        chatInput.disabled = isLoading;
        chatContainer.querySelectorAll('button[data-topic]').forEach((button) => {
            button.disabled = isLoading;
        });
    }
});
