document.addEventListener('DOMContentLoaded', () => {
    const depositForm = document.getElementById('deposit-form');
    const depositMessage = document.getElementById('deposit-message');
    const paymentMethodButtons = document.querySelectorAll('[data-payment-method]');
    const mpesaPaymentPanel = document.getElementById('mpesa-payment-panel');
    const cardPaymentPanel = document.getElementById('card-payment-panel');
    const mpesaGuidePanel = document.getElementById('mpesa-guide-panel');
    const cardGuidePanel = document.getElementById('card-guide-panel');
    const selectedPaymentMethodBadge = document.querySelector('.payment-method-badge');
    const selectedPaymentMethodSymbol = document.getElementById('selected-payment-method-symbol');
    const selectedPaymentMethodName = document.getElementById('selected-payment-method-name');
    const selectedPaymentMethodDescription = document.getElementById('selected-payment-method-description');
    const withdrawalFeed = document.getElementById('withdrawal-feed-track');
    const withdrawalFeedToggle = document.getElementById('withdrawal-feed-toggle');
    const claimDetailsToggle = document.getElementById('claim-details-toggle');
    const claimDetails = document.getElementById('claim-details');
    const claimAction = document.getElementById('claim-action');
    const claimDetailMessage = document.getElementById('claim-detail-message');
    const themeToggle = document.getElementById('theme-toggle');
    const body = document.body;
    const menuButton = document.getElementById('menu-button');
    const sidebar = document.getElementById('sidebar');
    const sidebarClose = document.getElementById('sidebar-close');
    const sidebarBackdrop = document.getElementById('sidebar-backdrop');
    let pendingPaymentId = 0;
    let pollingPaymentId = 0;
    const sampleWithdrawals = [
    "A. Mwangi", "B. Otieno", "C. Wanjiku", "D. Bonsori",
    "E. Njeri", "F. Kiptoo", "G. Chebet", "H. Kibet",
    "I. Said", "J. Kosgei", "K. Mutiso", "L. Wambui",
    "M. Musyoka", "N. Kiprono", "O. Nyambura", "P. Kilumo",
    "Q. Langat", "R. Bett", "S. Mumo", "T. Kiprotich",
    "U. Too", "V. Barasa", "W. Muthoni", "X. Karanja",
    "Y. Maina", "Z. Otieno"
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

    const setMenuOpen = (open) => {
        body.classList.toggle('sidebar-open', open);
        if (menuButton) menuButton.setAttribute('aria-expanded', String(open));
    };

    if (menuButton && sidebar) {
        menuButton.addEventListener('click', () => setMenuOpen(!body.classList.contains('sidebar-open')));
        sidebarClose?.addEventListener('click', () => setMenuOpen(false));
        sidebarBackdrop?.addEventListener('click', () => setMenuOpen(false));
        sidebar.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => setMenuOpen(false)));
        document.addEventListener('keydown', (event) => {
            if (event.key === 'Escape') setMenuOpen(false);
        });
    }

    const selectPaymentMethod = (method) => {
        const isCard = method === 'card';
        paymentMethodButtons.forEach((button) => {
            const selected = button.dataset.paymentMethod === method;
            button.classList.toggle('selected', selected);
            button.setAttribute('aria-pressed', String(selected));
        });
        if (mpesaPaymentPanel) mpesaPaymentPanel.hidden = isCard;
        if (cardPaymentPanel) cardPaymentPanel.hidden = !isCard;
        if (mpesaGuidePanel) mpesaGuidePanel.hidden = isCard;
        if (cardGuidePanel) cardGuidePanel.hidden = !isCard;
        if (selectedPaymentMethodBadge) selectedPaymentMethodBadge.classList.toggle('card', isCard);
        if (selectedPaymentMethodSymbol) selectedPaymentMethodSymbol.textContent = isCard ? '▭' : 'M';
        if (selectedPaymentMethodName) selectedPaymentMethodName.textContent = isCard ? 'Card' : 'M-PESA';
        if (selectedPaymentMethodDescription) {
            selectedPaymentMethodDescription.textContent = isCard ? 'Coming soon' : 'Available now';
        }
    };

    paymentMethodButtons.forEach((button) => {
        button.addEventListener('click', () => selectPaymentMethod(button.dataset.paymentMethod));
    });

    if (depositForm) {
        pendingPaymentId = Number(depositForm.dataset.pendingPaymentId || 0);

        depositForm.addEventListener('submit', async (event) => {
            event.preventDefault();

            const submitButton = depositForm.querySelector('button[type="submit"]');
            if (pendingPaymentId) {
                showDepositMessage('Checking the existing M-PESA request. No new prompt will be sent.', 'pending');
                setDepositLoading(submitButton, true);
                pollPaymentStatus(pendingPaymentId, submitButton);
                return;
            }

            const phoneInput = document.getElementById('deposit-phone');
            const amountInput = document.getElementById('deposit-amount');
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
            showDepositMessage('Sending M-PESA prompt to your phone...', 'pending');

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

                showDepositMessage(result.message || 'Check your phone and enter your M-PESA PIN.', 'pending');
                if (result.payment && result.payment.id) {
                    const pageUrl = depositForm.dataset.pageUrl || '/deposit';
                    pendingPaymentId = Number(result.payment.id);
                    depositForm.dataset.pendingPaymentId = String(pendingPaymentId);
                    history.replaceState(null, '', `${pageUrl}?attempt=${result.payment.id}`);
                    pollPaymentStatus(pendingPaymentId, submitButton);
                } else {
                    setDepositLoading(submitButton, false);
                }
            } catch (error) {
                showDepositMessage(error.message, 'error');
                setDepositLoading(submitButton, false);
            }
        });

        if (pendingPaymentId) {
            const submitButton = depositForm.querySelector('button[type="submit"]');
            showDepositMessage('Checking for M-PESA confirmation…', 'pending');
            setDepositLoading(submitButton, true);
            pollPaymentStatus(pendingPaymentId, submitButton);
        }
    }

    const agentFeeForm = document.getElementById('agent-fee-form');
    if (agentFeeForm) {
        const message = document.getElementById('agent-fee-message');
        const submitButton = agentFeeForm.querySelector('button[type="submit"]');
        const phoneInput = document.getElementById('agent-fee-phone');
        const csrfToken = agentFeeForm.querySelector('[name="csrf_token"]')?.value || '';
        let pendingPaymentId = Number(agentFeeForm.dataset.pendingPaymentId || 0);
        let pollingPaymentId = 0;

        const showAgentFeeMessage = (text, type) => {
            if (!message) return;
            message.textContent = text;
            message.className = `agent-fee-message ${type}`;
        };

        const pollAgentFeePayment = async (paymentId) => {
            if (pollingPaymentId === paymentId) return;
            pollingPaymentId = paymentId;
            let attempts = 0;
            const maxAttempts = 30;
            const statusUrl = agentFeeForm.dataset.statusUrlTemplate.replace('0', String(paymentId));
            const checkStatus = async () => {
                attempts += 1;
                try {
                    const response = await fetch(statusUrl);
                    const result = await response.json();
                    if (!response.ok) throw new Error(result.error || 'Could not check payment status.');
                    const payment = result.payment || {};

                    if (payment.status === 'paid' && payment.payment_type === 'agent_program_fee') {
                        pendingPaymentId = 0;
                        showAgentFeeMessage('Payment confirmed. Submitting your application for review…', 'success');
                        window.location.assign(`${agentFeeForm.dataset.pageUrl}?fee_payment=${payment.id}`);
                        return;
                    }
                    if (payment.status === 'failed') {
                        pendingPaymentId = 0;
                        agentFeeForm.dataset.pendingPaymentId = '';
                        pollingPaymentId = 0;
                        showAgentFeeMessage(payment.message || 'The payment was not completed. You can try again.', 'error');
                        if (submitButton) {
                            submitButton.disabled = false;
                            submitButton.textContent = 'Try payment again';
                        }
                        return;
                    }
                    if (attempts >= maxAttempts) {
                        pollingPaymentId = 0;
                        showAgentFeeMessage('We have not received confirmation yet. You can check again; this will not send another prompt.', 'pending');
                        if (submitButton) {
                            submitButton.disabled = false;
                            submitButton.textContent = 'Check payment status';
                        }
                        return;
                    }
                    window.setTimeout(checkStatus, 4000);
                } catch (error) {
                    if (attempts >= maxAttempts) {
                        pollingPaymentId = 0;
                        showAgentFeeMessage('Payment status is temporarily unavailable. Check again to resume without sending another prompt.', 'error');
                        if (submitButton) {
                            submitButton.disabled = false;
                            submitButton.textContent = 'Check payment status';
                        }
                        return;
                    }
                    showAgentFeeMessage(error.message || 'We could not check payment status. Retrying shortly.', 'error');
                    window.setTimeout(checkStatus, 4000);
                }
            };
            window.setTimeout(checkStatus, 4000);
        };

        agentFeeForm.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (pendingPaymentId) {
                showAgentFeeMessage('Checking the existing M-PESA request. No new prompt will be sent.', 'pending');
                if (submitButton) {
                    submitButton.disabled = true;
                    submitButton.textContent = 'Checking payment…';
                }
                pollAgentFeePayment(pendingPaymentId);
                return;
            }
            const phone = phoneInput?.value.trim() || '';
            const digitCount = phone.replace(/\D/g, '').length;
            if (digitCount < 9 || digitCount > 15) {
                showAgentFeeMessage('Enter a valid phone number that can receive an M-PESA prompt.', 'error');
                phoneInput?.focus();
                return;
            }

            if (submitButton) {
                submitButton.disabled = true;
                submitButton.textContent = 'Sending secure payment prompt…';
            }
            showAgentFeeMessage('Requesting an M-PESA prompt for KES 2,000…', 'pending');
            try {
                const response = await fetch(agentFeeForm.dataset.paymentUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
                    body: JSON.stringify({ phone })
                });
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || 'Could not start the payment.');
                if (!result.payment?.id) throw new Error('Payment request was accepted without a status reference. Refresh and check your application status.');
                pendingPaymentId = Number(result.payment.id);
                agentFeeForm.dataset.pendingPaymentId = String(pendingPaymentId);
                showAgentFeeMessage(result.message || 'Approve the prompt on your phone. We are checking for confirmation.', 'pending');
                pollAgentFeePayment(pendingPaymentId);
            } catch (error) {
                showAgentFeeMessage(error.message || 'Could not start the payment. Try again.', 'error');
                if (submitButton) {
                    submitButton.disabled = false;
                    submitButton.textContent = 'Try payment again';
                }
            }
        });

        if (pendingPaymentId) {
            if (submitButton) {
                submitButton.disabled = true;
                submitButton.textContent = 'Waiting for M-PESA confirmation…';
            }
            showAgentFeeMessage('An M-PESA prompt is awaiting confirmation on your phone.', 'pending');
            pollAgentFeePayment(pendingPaymentId);
        }
    }

    if (withdrawalFeed) {
        const prefersReducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        let scrollingPaused = prefersReducedMotion;
        let scrollTimer = null;
        let transitionTimer = null;

        const randomSampleIndex = () => {
            let index;
            do {
                index = Math.floor(Math.random() * sampleWithdrawals.length);
            } while (index === previousWithdrawalIndex);
            previousWithdrawalIndex = index;
            return index;
        };

        const populateWithdrawalRow = (row) => {
            const phoneNumber = `07${String(Math.floor(Math.random() * 100000000)).padStart(8, '0')}`;
            const amount = (Math.floor(Math.random() * 540) + 60) * 50;
            row.querySelector('.withdrawal-sample-name').textContent = sampleWithdrawals[randomSampleIndex()];
            row.querySelector('.withdrawal-sample-phone').textContent = `${phoneNumber.slice(0, 3)} **** ${phoneNumber.slice(-3)}`;
            row.querySelector('.withdrawal-sample-amount').textContent = `KES ${amount.toLocaleString()}`;
            row.querySelector('time').textContent = withdrawalTimes[Math.floor(Math.random() * withdrawalTimes.length)];
        };

        Array.from(withdrawalFeed.children).forEach(populateWithdrawalRow);

        const updateToggle = () => {
            if (!withdrawalFeedToggle) return;
            withdrawalFeedToggle.textContent = scrollingPaused ? 'Resume scrolling' : 'Pause scrolling';
            withdrawalFeedToggle.setAttribute('aria-pressed', String(scrollingPaused));
        };

        const scheduleNextScroll = () => {
            window.clearTimeout(scrollTimer);
            if (scrollingPaused || document.hidden) return;
            scrollTimer = window.setTimeout(scrollNextWithdrawal, 2600);
        };

        const scrollNextWithdrawal = () => {
            if (scrollingPaused || !withdrawalFeed.firstElementChild) return;
            const firstRow = withdrawalFeed.firstElementChild;
            const nextRow = firstRow.cloneNode(true);
            populateWithdrawalRow(nextRow);
            withdrawalFeed.appendChild(nextRow);

            const rowHeight = firstRow.getBoundingClientRect().height;
            withdrawalFeed.style.transition = 'transform 620ms cubic-bezier(0.22, 0.75, 0.25, 1)';
            window.requestAnimationFrame(() => {
                withdrawalFeed.style.transform = `translateY(-${rowHeight}px)`;
            });

            window.clearTimeout(transitionTimer);
            transitionTimer = window.setTimeout(() => {
                firstRow.remove();
                withdrawalFeed.style.transition = 'none';
                withdrawalFeed.style.transform = 'translateY(0)';
                scheduleNextScroll();
            }, 660);
        };

        withdrawalFeedToggle?.addEventListener('click', () => {
            scrollingPaused = !scrollingPaused;
            updateToggle();
            if (scrollingPaused) {
                window.clearTimeout(scrollTimer);
            } else {
                scheduleNextScroll();
            }
        });

        document.addEventListener('visibilitychange', scheduleNextScroll);
        updateToggle();
        scheduleNextScroll();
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

    function showDepositMessage(message, type) {
        if (!depositMessage) return;
        depositMessage.textContent = message;
        depositMessage.className = `deposit-message ${type}`;
    }

    async function pollPaymentStatus(paymentId, button) {
        if (pollingPaymentId === paymentId) return;
        pollingPaymentId = paymentId;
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
                    pendingPaymentId = 0;
                    depositForm.dataset.pendingPaymentId = '';
                    window.location.assign(`/payments/${payment.id}/success`);
                    return;
                }

                if (payment.status === 'failed') {
                    showDepositMessage(payment.message || 'M-PESA payment was not completed.', 'error');
                    history.replaceState(null, '', depositForm.dataset.pageUrl || '/deposit');
                    pendingPaymentId = 0;
                    depositForm.dataset.pendingPaymentId = '';
                    pollingPaymentId = 0;
                    setDepositLoading(button, false);
                    return;
                }

                if (attempts >= maxAttempts) {
                    pollingPaymentId = 0;
                    showDepositMessage('We have not received confirmation yet. Check again when ready; this will not send another M-PESA prompt.', 'pending');
                    setDepositLoading(button, false, 'Check payment status');
                    return;
                }

                if (button) button.disabled = true;
                setTimeout(checkStatus, 4000);
            } catch {
                if (attempts >= maxAttempts) {
                    pollingPaymentId = 0;
                    showDepositMessage('Payment status is temporarily unavailable. Check again to resume without sending another prompt.', 'error');
                    setDepositLoading(button, false, 'Check payment status');
                    return;
                }
                showDepositMessage('We temporarily could not check payment status. Retrying shortly.', 'error');
                setTimeout(checkStatus, 4000);
            }
        };

        setTimeout(checkStatus, 4000);
    }

    function setDepositLoading(button, isLoading, idleLabel) {
        if (!button) return;
        button.disabled = isLoading;
        button.textContent = isLoading ? 'Waiting for confirmation...' : (idleLabel || 'Send M-PESA prompt');
    }
});
