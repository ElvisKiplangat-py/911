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
                    [],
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
                appendMessage(getGuidedFallback(message, topic), 'bot');
            }
        } catch (error) {
            console.error('Support assistant request failed:', error);
            appendMessage(getGuidedFallback(message, topic), 'bot');
        } finally {
            window.clearTimeout(timeoutId);
            setLoading(false);
        }
    }

    function getGuidedFallback(message, topic) {
        const key = topic || inferTopic(message);
        return guidedResponses[key] || guidedResponses.menu
            || 'I can help with the topics in the menu above. Choose one to see the guided steps.';
    }

    function inferTopic(message) {
        const normalized = message.toLowerCase();
        const terms = [
            ['deposits', ['deposit', 'recharge', 'top up', 'topup', 'paystack', 'paypal', 'm-pesa', 'mpesa']],
            ['withdrawals', ['withdraw', 'payout', 'cash out']],
            ['packages', ['package', 'task', 'pass', 'submission']],
            ['wallet', ['wallet', 'cashback', 'cash back', 'claim', 'balance']],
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
        chatContainer.querySelectorAll('button[data-topic]').forEach((button) => {
            button.disabled = isLoading;
        });
    }
});
