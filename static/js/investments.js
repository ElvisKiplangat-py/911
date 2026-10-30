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
            form.dataset.confirmMessage = `${packageName} costs ${principal}. You selected ${period} (${returnLabel}); the listed amount at maturity is ${maturity}. Review these terms before confirming.`;
        };

        form.querySelectorAll('input[name="term"]').forEach((input) => {
            input.addEventListener('change', updateConfirmation);
        });
        updateConfirmation();
    });

    const readyCard = document.getElementById('investment-ready-release');
    if (readyCard) readyCard.scrollIntoView({ block: 'center', behavior: 'smooth' });
})();
