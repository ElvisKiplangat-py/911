document.addEventListener('DOMContentLoaded', () => {
    const chatForm = document.getElementById('chat-form');
    const chatInput = document.getElementById('chat-input');
    const chatWindow = document.getElementById('chat-window');
    const csrfToken = chatForm?.querySelector('[name="csrf_token"]')?.value || '';

    if (!chatForm || !chatInput || !chatWindow) {
        return;
    }

    chatForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        const userMessage = chatInput.value.trim();

        if (!userMessage) {
            return;
        }

        appendMessage(userMessage, 'user');
        chatInput.value = '';
        setLoading(true);

        try {
            const response = await fetch('/ask', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRF-Token': csrfToken,
                },
                body: JSON.stringify({ message: userMessage }),
            });

            if (!response.ok) {
                throw new Error(`Server error: ${response.status}`);
            }

            const data = await response.json();

            if (data.response) {
                appendMessage(data.response, 'bot');
            } else if (data.error) {
                appendMessage(`Error: ${data.error}`, 'bot');
            }

        } catch (error) {
            console.error('Error sending message:', error);
            appendMessage('Sorry, something went wrong. Email support if this is urgent.', 'bot');
        } finally {
            setLoading(false);
        }
    });

    function appendMessage(message, sender) {
        const messageElement = document.createElement('div');
        messageElement.classList.add('message', `${sender}-message`);
        
        const paragraph = document.createElement('p');
        paragraph.textContent = message;
        messageElement.appendChild(paragraph);
        
        chatWindow.appendChild(messageElement);

        chatWindow.scrollTop = chatWindow.scrollHeight;
    }

    function setLoading(isLoading) {
        const button = chatForm.querySelector('button[type="submit"]');
        if (!button) return;
        button.disabled = isLoading;
        button.textContent = isLoading ? 'Sending...' : 'Send';
    }
});
