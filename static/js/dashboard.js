document.addEventListener('DOMContentLoaded', () => {
    const depositForm = document.getElementById('deposit-form');
    const depositMessage = document.getElementById('deposit-message');
    const withdrawalName = document.getElementById('withdrawal-name');
    const withdrawalAmount = document.getElementById('withdrawal-amount');
    const withdrawalTime = document.getElementById('withdrawal-time');
    const claimDetailsToggle = document.getElementById('claim-details-toggle');
    const claimDetails = document.getElementById('claim-details');
    const claimAction = document.getElementById('claim-action');
    const claimDetailMessage = document.getElementById('claim-detail-message');
    const themeToggle = document.getElementById('theme-toggle');
    const body = document.body;
    const sampleWithdrawals = [
    "A. Mwangi", "B. Otieno", "C. Wanjiku", "D. Kamau",
    "E. Njeri", "F. Kiptoo", "G. Chebet", "H. Kibet",
    "I. Cheruiyot", "J. Kosgei", "K. Mutiso", "L. Wambui",
    "M. Musyoka", "N. Kiprono", "O. Nyambura", "P. Rotich",
    "Q. Langat", "R. Bett", "S. Korir", "T. Kiprotich",
    "U. Too", "V. Barasa", "W. Muthoni", "X. Karanja",
    "Y. Maina", "Z. Cheserek"
];

const withdrawalTimes = [
    "Just now",
    "10 seconds ago",
    "25 seconds ago",
    "40 seconds ago",
    "1 minute ago",
    "2 minutes ago",
    "3 minutes ago",
    "5 minutes ago"
];

let previousWithdrawalIndex = -1;

    const applyTheme = () => {
        const savedTheme = localStorage.getItem('theme');
        if (savedTheme === 'dark') {
            body.classList.add('dark-mode');
            if (themeToggle) themeToggle.checked = true;
        } else {
            body.classList.remove('dark-mode');
            if (themeToggle) themeToggle.checked = false;
        }
    };

    const handleToggleChange = () => {
        if (themeToggle.checked) {
            body.classList.add('dark-mode');
            localStorage.setItem('theme', 'dark');
        } else {
            body.classList.remove('dark-mode');
            localStorage.setItem('theme', 'light');
        }
    };

    applyTheme();
    if (themeToggle) {
        themeToggle.addEventListener('change', handleToggleChange);
    }

    if (depositForm) {
        depositForm.addEventListener('submit', async (event) => {
            event.preventDefault();

            const phoneInput = document.getElementById('deposit-phone');
            const amountInput = document.getElementById('deposit-amount');
            const submitButton = depositForm.querySelector('button[type="submit"]');
            const phone = phoneInput ? phoneInput.value.trim() : '';
            const amount = amountInput ? Number(amountInput.value) : 0;
            const digitCount = phone.replace(/\D/g, '').length;

            if (digitCount < 9 || digitCount > 15) {
                showDepositMessage('Enter a valid phone number before depositing.', 'error');
                if (phoneInput) phoneInput.focus();
                return;
            }

            if (!amount || amount < 50) {
                showDepositMessage('Enter a valid deposit amount.', 'error');
                if (amountInput) amountInput.focus();
                return;
            }

            setDepositLoading(submitButton, true);
            showDepositMessage('Sending M-PESA prompt to your phone...', 'success');

            try {
                const response = await fetch(depositForm.dataset.depositUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ phone, amount })
                });
                const result = await response.json();

                if (!response.ok) {
                    throw new Error(result.error || 'Could not send M-PESA prompt.');
                }

                showDepositMessage(result.message || 'Check your phone and enter your M-PESA PIN.', 'success');
                if (result.payment && result.payment.id) {
                    pollPaymentStatus(result.payment.id, submitButton);
                } else {
                    setDepositLoading(submitButton, false);
                }
            } catch (error) {
                showDepositMessage(error.message, 'error');
                setDepositLoading(submitButton, false);
            }
        });
    }

    if (withdrawalName && withdrawalAmount && withdrawalTime) {
        showNextSampleWithdrawal();
    }

    if (claimDetailsToggle && claimDetails) {
        claimDetailsToggle.addEventListener('click', () => {
            const isOpen = !claimDetails.hidden;
            claimDetails.hidden = isOpen;
            claimDetailsToggle.setAttribute('aria-expanded', String(!isOpen));
            claimDetailsToggle.textContent = isOpen ? 'View Claim Details' : 'Hide Claim Details';

            if (!isOpen) {
                claimDetails.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
            }
        });
    }

    if (claimAction && claimDetailMessage) {
        claimAction.addEventListener('click', () => {
            if (claimAction.disabled) return;
            claimAction.disabled = true;
            claimAction.textContent = 'Claim Submitted';
            claimDetailMessage.textContent = 'Your cashback claim has been submitted for review.';
            claimDetailMessage.classList.add('success');
        });
    }

    function randomAmount() {
    const amount = (Math.floor(Math.random() * 540) + 60) * 50;
    return "KES " + amount.toLocaleString();
}

function randomDelay() {
    return Math.floor(Math.random() * 7000) + 3000; // 3–10 seconds
}

function showNextSampleWithdrawal() {

    let randomIndex;

    do {
        randomIndex = Math.floor(Math.random() * sampleWithdrawals.length);
    } while (randomIndex === previousWithdrawalIndex);

    previousWithdrawalIndex = randomIndex;

    withdrawalName.textContent = sampleWithdrawals[randomIndex];
    withdrawalAmount.textContent = randomAmount();

    withdrawalTime.textContent =
        withdrawalTimes[Math.floor(Math.random() * withdrawalTimes.length)];

    // Schedule the next update after a random delay
    setTimeout(showNextSampleWithdrawal, randomDelay());
}

    function showDepositMessage(message, type) {
        if (!depositMessage) return;
        depositMessage.textContent = message;
        depositMessage.className = `deposit-message ${type}`;
    }

    async function pollPaymentStatus(paymentId, button) {
        const statusUrl = `/payments/${paymentId}/status`;
        let attempts = 0;
        const maxAttempts = 30;

        const checkStatus = async () => {
            attempts += 1;
            try {
                const response = await fetch(statusUrl);
                const result = await response.json();

                if (!response.ok) {
                    throw new Error(result.error || 'Could not confirm payment status.');
                }

                const payment = result.payment || {};
                if (payment.status === 'paid') {
                    showDepositMessage('Deposit received successfully.', 'success');
                    setTimeout(() => window.location.reload(), 900);
                    return;
                }

                if (payment.status === 'failed') {
                    showDepositMessage(payment.message || 'M-PESA payment was not completed.', 'error');
                    setDepositLoading(button, false);
                    return;
                }

                if (attempts < maxAttempts) {
                    setTimeout(checkStatus, 4000);
                    return;
                }

                showDepositMessage('Prompt sent. Complete it on your phone, then refresh to confirm.', 'success');
                setDepositLoading(button, false);
            } catch (error) {
                showDepositMessage(error.message, 'error');
                setDepositLoading(button, false);
            }
        };

        setTimeout(checkStatus, 4000);
    }

    function setDepositLoading(button, isLoading) {
        if (!button) return;
        button.disabled = isLoading;
        button.textContent = isLoading ? 'Waiting for PIN...' : 'Send M-PESA Prompt';
    }
});
