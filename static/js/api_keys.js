document.addEventListener('DOMContentLoaded', function() {
    const copyButtons = document.querySelectorAll('.copy-btn');

    copyButtons.forEach(button => {
        const originalLabel = button.textContent.trim();
        button.addEventListener('click', function() {
            const valueToCopy = this.getAttribute('data-copy-value');
            navigator.clipboard.writeText(valueToCopy).then(() => {
                this.textContent = 'Copied';
                setTimeout(() => {
                    this.textContent = originalLabel;
                }, 2000);
            }).catch(err => {
                console.error('Failed to copy text: ', err);
                this.textContent = 'Copy failed';
                setTimeout(() => {
                    this.textContent = originalLabel;
                }, 2000);
            });
        });
    });
});
