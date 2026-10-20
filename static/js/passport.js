document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('[data-copy-target]').forEach((button) => {
        const input = document.getElementById(button.dataset.copyTarget);
        if (!input) return;

        const defaultLabel = button.textContent.trim() || 'Copy';
        let feedbackTimer;

        const showFeedback = (message) => {
            button.textContent = message;
            button.setAttribute('aria-label', message);
            window.clearTimeout(feedbackTimer);
            feedbackTimer = window.setTimeout(() => {
                button.textContent = defaultLabel;
                button.removeAttribute('aria-label');
            }, 1800);
        };

        const fallbackCopy = () => {
            input.focus();
            input.select();
            input.setSelectionRange(0, input.value.length);
            return document.execCommand('copy');
        };

        button.addEventListener('click', async () => {
            try {
                if (navigator.clipboard && window.isSecureContext) {
                    await navigator.clipboard.writeText(input.value);
                } else if (!fallbackCopy()) {
                    throw new Error('Copy command was rejected');
                }
                showFeedback('Copied!');
            } catch (_error) {
                showFeedback('Select link');
                input.focus();
                input.select();
                input.setSelectionRange(0, input.value.length);
            }
        });
    });
});
