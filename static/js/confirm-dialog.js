(() => {
    const dialog = document.getElementById('site-confirm-dialog');
    const eyebrow = document.getElementById('site-confirm-eyebrow');
    const title = document.getElementById('site-confirm-title');
    const message = document.getElementById('site-confirm-message');
    const safety = document.getElementById('site-confirm-safety');
    const cancelButton = document.getElementById('site-confirm-cancel');
    const continueButton = document.getElementById('site-confirm-continue');
    if (!dialog || !eyebrow || !title || !message || !safety || !cancelButton || !continueButton) return;

    let pendingForm = null;
    let confirmedForm = null;

    document.querySelectorAll('form[data-sva-confirm]').forEach((form) => {
        form.addEventListener('submit', (event) => {
            if (confirmedForm === form) {
                confirmedForm = null;
                return;
            }

            event.preventDefault();
            pendingForm = form;
            eyebrow.textContent = form.dataset.confirmEyebrow || 'Review before continuing';
            title.textContent = form.dataset.confirmTitle || 'Confirm this action';
            message.textContent = form.dataset.confirmMessage || 'Review the details before continuing.';
            const safetyText = form.dataset.confirmSafety || '';
            safety.textContent = safetyText;
            safety.hidden = !safetyText;
            continueButton.textContent = form.dataset.confirmContinue || 'Continue';

            if (typeof dialog.showModal === 'function') {
                dialog.showModal();
                cancelButton.focus();
            } else {
                confirmedForm = form;
                form.requestSubmit();
            }
        });
    });

    cancelButton.addEventListener('click', () => dialog.close('cancel'));
    dialog.addEventListener('close', () => {
        pendingForm = null;
    });
    continueButton.addEventListener('click', () => {
        if (!pendingForm) return;
        const form = pendingForm;
        pendingForm = null;
        confirmedForm = form;
        dialog.close('confirm');
        form.requestSubmit();
    });
})();
