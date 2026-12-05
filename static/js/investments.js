(() => {
    document.querySelectorAll('.investment-purchase-form').forEach((form) => {
        const updateConfirmation = () => {
            const chosen = form.querySelector('input[name="term"]:checked');
            if (!chosen) return;
            const option = chosen.closest('.investment-term-option');
            const period = option?.querySelector('.investment-term-copy strong')?.textContent?.trim();
            const returnLabel = option?.querySelector('.investment-term-copy small')?.textContent?.trim();
            const maturity = option?.querySelector('.investment-term-total')?.textContent?.trim();
            const packageName = form.dataset.packageName || 'this package';
            const principal = form.dataset.packagePriceLabel || '';
            form.dataset.confirmTitle = `Confirm ${packageName} investment?`;
            form.dataset.confirmMessage = `You selected the ${packageName} package (${principal}) with a ${period} lock. ${returnLabel}. Total at maturity: ${maturity}. Continue with this investment?`;
        };

        form.querySelectorAll('input[name="term"]').forEach((input) => {
            input.addEventListener('change', updateConfirmation);
        });
        updateConfirmation();
    });

    // A matured investment release gets one explicit confirmation. The backend
    // still rechecks ownership, maturity, and paid status under a row lock.
    document.querySelectorAll('.investment-maturity-form').forEach((form) => {
        const dialog = document.querySelector(form.dataset.dialogTarget);
        const releaseButton = dialog?.querySelector('[data-investment-release-confirm]');
        if (!dialog || typeof dialog.showModal !== 'function' || !releaseButton) return;

        let confirmed = false;
        form.addEventListener('submit', (event) => {
            if (confirmed) return;
            event.preventDefault();
            dialog.showModal();
        });

        dialog.querySelector('[data-investment-release-close]')?.addEventListener('click', () => dialog.close());
        releaseButton.addEventListener('click', () => {
            if (!form.reportValidity()) return;
            confirmed = true;
            releaseButton.disabled = true;
            form.requestSubmit();
        });
    });

    const readyCard = document.getElementById('investment-ready-release');
    if (readyCard) readyCard.scrollIntoView({ block: 'center', behavior: 'smooth' });
})();
