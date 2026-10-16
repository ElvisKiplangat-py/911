document.addEventListener('DOMContentLoaded', () => {
    const chatForm = document.getElementById('chat-form');
    const chatInput = document.getElementById('chat-input');
    const chatWindow = document.getElementById('chat-window');
    const csrfToken = chatForm?.querySelector('[name="csrf_token"]')?.value || '';
    const askUrl = chatForm?.dataset.askUrl || '/ask';

    if (!chatForm || !chatInput || !chatWindow) return;

    chatForm.addEventListener('submit', (event) => {
        event.preventDefault();
        const message = chatInput.value.trim();
        if (!message) return;
        chatInput.value = '';
        sendMessage(message);
    });

    chatWindow.addEventListener('click', (event) => {
        const button = event.target.closest('button[data-topic]');
        if (!button || button.disabled) return;
        sendMessage(button.textContent.trim(), button.dataset.topic);
    });

    async function sendMessage(message, topic = null) {
        appendMessage(message, 'user');
        setLoading(true);
        const controller = new AbortController();
        // Flask's Gemini request has a 15 second provider timeout and then
        // returns the guided answer. Leave a small buffer for that response.
        const timeoutId = window.setTimeout(() => controller.abort(), 22000);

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
            const data = await response.json();

            if (!response.ok) {
                appendMessage(data.error || 'I could not process that request. Please try again or contact support.', 'bot');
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
            }
        } catch (error) {
            console.error('Support assistant request failed:', error);
            appendMessage(
                error.name === 'AbortError'
                    ? 'This is taking longer than expected. Please try again or use Contact details for help.'
                    : 'The support assistant is temporarily unavailable. Please use Contact details for help.',
                'bot',
            );
        } finally {
            window.clearTimeout(timeoutId);
            setLoading(false);
        }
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

        const paragraph = document.createElement('p');
        paragraph.textContent = message;
        messageElement.appendChild(paragraph);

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

    function setLoading(isLoading) {
        const sendButton = chatForm.querySelector('button[type="submit"]');
        if (sendButton) {
            sendButton.disabled = isLoading;
            sendButton.textContent = isLoading ? 'Loading…' : 'Send';
        }
        chatInput.disabled = isLoading;
        chatWindow.querySelectorAll('button[data-topic]').forEach((button) => {
            button.disabled = isLoading;
        });
    }
});
