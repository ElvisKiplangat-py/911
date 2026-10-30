document.addEventListener('DOMContentLoaded', () => {
    const depositForm = document.getElementById('deposit-form');
    const depositMessage = document.getElementById('deposit-message');
    const paymentMethodButtons = document.querySelectorAll('.payment-method-option[data-payment-method]');
    const mpesaPaymentPanel = document.getElementById('mpesa-payment-panel');
    const cardPaymentPanel = document.getElementById('card-payment-panel');
    const paypalPaymentPanel = document.getElementById('paypal-payment-panel');
    const mpesaGuidePanel = document.getElementById('mpesa-guide-panel');
    const cardGuidePanel = document.getElementById('card-guide-panel');
    const paypalGuidePanel = document.getElementById('paypal-guide-panel');
    const selectedPaymentMethodBadge = document.querySelector('.payment-method-badge');
    const selectedPaymentMethodName = document.getElementById('selected-payment-method-name');
    const selectedPaymentMethodDescription = document.getElementById('selected-payment-method-description');
    const paymentSelectionPrompt = document.getElementById('payment-selection-prompt');
    const withdrawalFeedWindow = document.getElementById('dashboard-activity-window');
    const withdrawalFeedTrack = document.getElementById('dashboard-activity-track');
    const withdrawalFeedToggle = document.getElementById('dashboard-activity-toggle');
    const themeToggle = document.getElementById('theme-toggle');
    const body = document.body;
    const menuButton = document.getElementById('menu-button');
    const sidebar = document.getElementById('sidebar');
    const sidebarClose = document.getElementById('sidebar-close');
    const sidebarBackdrop = document.getElementById('sidebar-backdrop');
    let pendingPaymentId = 0;
    let pollingPaymentId = 0;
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

    if (withdrawalFeedWindow && withdrawalFeedTrack && withdrawalFeedToggle) {
        const withdrawalRows = withdrawalFeedTrack.querySelectorAll('.withdrawal-activity-row');
        const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        let scrollingPaused = reducedMotion;
        let scrollTimer = null;

        const updateWithdrawalScrollButton = () => {
            withdrawalFeedToggle.textContent = scrollingPaused ? 'Resume' : 'Pause';
            withdrawalFeedToggle.setAttribute('aria-pressed', String(scrollingPaused));
        };

        const scheduleWithdrawalScroll = () => {
            window.clearTimeout(scrollTimer);
            if (scrollingPaused || document.hidden || withdrawalRows.length < 4) return;

            scrollTimer = window.setTimeout(() => {
                const maxScroll = withdrawalFeedWindow.scrollHeight - withdrawalFeedWindow.clientHeight;
                if (maxScroll <= 0) return;

                const rowStep = withdrawalRows[0].getBoundingClientRect().height || 56;
                const nextScroll = withdrawalFeedWindow.scrollTop + rowStep;
                const targetScroll = nextScroll >= maxScroll - 1 ? maxScroll : nextScroll;
                withdrawalFeedWindow.scrollTo({
                    top: targetScroll,
                    behavior: reducedMotion ? 'auto' : 'smooth'
                });

                if (targetScroll >= maxScroll - 1) {
                    scrollTimer = window.setTimeout(() => {
                        withdrawalFeedWindow.scrollTo({
                            top: 0,
                            behavior: reducedMotion ? 'auto' : 'smooth'
                        });
                        scheduleWithdrawalScroll();
                    }, 1100);
                    return;
                }

                scheduleWithdrawalScroll();
            }, 2800);
        };

        withdrawalFeedToggle.addEventListener('click', () => {
            scrollingPaused = !scrollingPaused;
            updateWithdrawalScrollButton();
            scheduleWithdrawalScroll();
        });
        withdrawalFeedWindow.addEventListener('pointerenter', () => {
            window.clearTimeout(scrollTimer);
        });
        withdrawalFeedWindow.addEventListener('pointerleave', scheduleWithdrawalScroll);
        withdrawalFeedWindow.addEventListener('focusin', () => {
            window.clearTimeout(scrollTimer);
        });
        withdrawalFeedWindow.addEventListener('focusout', scheduleWithdrawalScroll);
        document.addEventListener('visibilitychange', scheduleWithdrawalScroll);
        updateWithdrawalScrollButton();
        scheduleWithdrawalScroll();
    }

    const selectPaymentMethod = (method) => {
        const hasSelection = ['mpesa', 'card', 'paypal'].includes(method);
        const isCard = method === 'card';
        const isPaypal = method === 'paypal';
        const isMpesa = method === 'mpesa';
        paymentMethodButtons.forEach((button) => {
            const selected = hasSelection && button.dataset.paymentMethod === method;
            button.classList.toggle('selected', selected);
            button.setAttribute('aria-pressed', String(selected));
        });
        if (mpesaPaymentPanel) mpesaPaymentPanel.hidden = !isMpesa;
        if (cardPaymentPanel) cardPaymentPanel.hidden = !isCard;
        if (paypalPaymentPanel) paypalPaymentPanel.hidden = !isPaypal;
        if (mpesaGuidePanel) mpesaGuidePanel.hidden = !isMpesa;
        if (cardGuidePanel) cardGuidePanel.hidden = !isCard;
        if (paypalGuidePanel) paypalGuidePanel.hidden = !isPaypal;
        if (paymentSelectionPrompt) paymentSelectionPrompt.hidden = hasSelection;
        if (selectedPaymentMethodBadge) {
            selectedPaymentMethodBadge.classList.toggle('card', isCard);
            selectedPaymentMethodBadge.classList.toggle('paypal', isPaypal);
            selectedPaymentMethodBadge.dataset.paymentMethod = hasSelection ? method : '';
        }
        if (selectedPaymentMethodName) {
            selectedPaymentMethodName.textContent = isCard ? 'Card' : (isPaypal ? 'PayPal' : (isMpesa ? 'M-PESA' : 'Select a payment method'));
        }
        if (selectedPaymentMethodDescription) {
            selectedPaymentMethodDescription.textContent = isCard
                ? 'Secure checkout by Paystack'
                : (isPaypal ? 'Secure checkout' : (isMpesa ? 'Available now' : 'Choose one below to continue.'));
        }
    };

    paymentMethodButtons.forEach((button) => {
        button.addEventListener('click', () => selectPaymentMethod(button.dataset.paymentMethod));
    });
    selectPaymentMethod(null);

    if (depositForm) {
        const depositCsrfToken = depositForm.querySelector('[name="csrf_token"]')?.value || '';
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
            const minimumDeposit = amountInput ? Number(amountInput.min || 500) : 500;
            const digitCount = phone.replace(/\D/g, '').length;

            if (digitCount < 9 || digitCount > 15) {
                showDepositMessage('Enter a valid phone number before recharging.', 'error');
                if (phoneInput) phoneInput.focus();
                return;
            }

            if (!amount || amount < minimumDeposit) {
                showDepositMessage(`Minimum wallet recharge is KES ${minimumDeposit.toLocaleString()}.`, 'error');
                if (amountInput) amountInput.focus();
                return;
            }

            setDepositLoading(submitButton, true);
            showDepositMessage('Sending M-PESA prompt to your phone...', 'pending');

            try {
                const response = await fetch(depositForm.dataset.depositUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': depositCsrfToken },
                    body: JSON.stringify({ phone, amount })
                });
                const result = await response.json();

                if (!response.ok) {
                    throw new Error(result.error || 'Could not send M-PESA prompt.');
                }

                showDepositMessage(result.message || 'Check your phone and enter your M-PESA PIN.', 'pending');
                if (result.payment && result.payment.id) {
                    const pageUrl = depositForm.dataset.pageUrl || '/recharge';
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

    const paypalDepositForm = document.getElementById('paypal-deposit-form');
    if (paypalDepositForm) {
        const amountInput = document.getElementById('paypal-deposit-amount');
        const quote = document.getElementById('paypal-usd-quote');
        const message = document.getElementById('paypal-deposit-message');
        const submitButton = document.getElementById('paypal-deposit-submit');
        const csrfToken = paypalDepositForm.querySelector('[name="csrf_token"]')?.value || '';
        const rate = Number(paypalDepositForm.dataset.kesPerUsd || 0);
        const depositDisplayCurrency = paypalDepositForm.dataset.displayCurrency || 'KES';
        const depositDisplayRate = Number(paypalDepositForm.dataset.displayRate || 0);
        const configured = paypalDepositForm.dataset.configured === 'true';

        const updatePaypalQuote = () => {
            if (!quote) return;
            const amount = Number(amountInput?.value || 0);
            if (!configured || !rate) {
                quote.textContent = 'Unavailable';
            } else if (!amount || amount <= 0) {
                quote.textContent = 'USD —';
            } else {
                const usdAmount = depositDisplayCurrency === 'USD'
                    ? (depositDisplayRate ? amount * depositDisplayRate / rate : 0)
                    : amount / rate;
                quote.textContent = usdAmount ? `USD ${usdAmount.toFixed(2)}` : 'Unavailable';
            }
        };
        amountInput?.addEventListener('input', updatePaypalQuote);
        updatePaypalQuote();

        paypalDepositForm.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (!configured) {
                if (message) {
                    message.textContent = 'PayPal sandbox settings are incomplete. Use M-PESA or ask the site administrator to finish setup.';
                    message.className = 'deposit-message error';
                }
                return;
            }

            const amount = Number(amountInput?.value || 0);
            const minimum = Number(paypalDepositForm.dataset.minimum || 500);
            if (!Number.isFinite(amount) || amount <= 0 || (depositDisplayCurrency === 'KES' && !Number.isInteger(amount)) || amount < minimum) {
                if (message) {
                    message.textContent = `Minimum wallet recharge is ${depositDisplayCurrency} ${minimum.toLocaleString()}.`;
                    message.className = 'deposit-message error';
                }
                amountInput?.focus();
                return;
            }

            if (submitButton) {
                submitButton.disabled = true;
                submitButton.textContent = 'Starting secure checkout…';
            }
            if (message) {
                message.textContent = 'Creating a PayPal order. You will review the USD charge before paying.';
                message.className = 'deposit-message pending';
            }

            try {
                const response = await fetch(paypalDepositForm.dataset.orderUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
                    body: JSON.stringify({ amount })
                });
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || 'Could not start PayPal checkout.');
                if (!result.approval_url || !result.approval_url.startsWith('https://')) {
                    throw new Error('PayPal did not return a valid checkout link. Try again.');
                }
                window.location.assign(result.approval_url);
            } catch (error) {
                if (message) {
                    message.textContent = error.message || 'PayPal checkout could not start. Try again.';
                    message.className = 'deposit-message error';
                }
                if (submitButton) {
                    submitButton.disabled = false;
                    submitButton.textContent = 'Try PayPal again';
                }
            }
        });
    }

    const paystackDepositForm = document.getElementById('paystack-deposit-form');
    if (paystackDepositForm) {
        const amountInput = document.getElementById('paystack-deposit-amount');
        const message = document.getElementById('paystack-deposit-message');
        const submitButton = document.getElementById('paystack-deposit-submit');
        const csrfToken = paystackDepositForm.querySelector('[name="csrf_token"]')?.value || '';
        const configured = paystackDepositForm.dataset.configured === 'true';
        const currency = paystackDepositForm.dataset.displayCurrency || 'KES';

        amountInput?.addEventListener('input', () => {
            if (message?.classList.contains('error')) {
                message.textContent = '';
                message.className = 'deposit-message';
            }
        });

        paystackDepositForm.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (!configured) {
                if (message) {
                    message.textContent = 'Card checkout is temporarily unavailable for this currency. Choose PayPal or contact support.';
                    message.className = 'deposit-message error';
                }
                return;
            }

            const rawAmount = amountInput?.value?.trim() || '';
            const amount = Number(rawAmount);
            const minimum = Number(paystackDepositForm.dataset.minimum || 500);
            const validAmountFormat = currency === 'KES'
                ? /^\d{1,9}$/.test(rawAmount)
                : /^\d{1,9}(?:\.\d{1,2})?$/.test(rawAmount);
            if (!Number.isFinite(amount) || amount <= 0 || !validAmountFormat || amount < minimum) {
                if (message) {
                    if (!validAmountFormat) {
                        message.textContent = currency === 'KES'
                            ? 'Enter a whole KES amount.'
                            : 'Enter a USD amount with no more than two decimal places.';
                    } else {
                        message.textContent = `Minimum wallet recharge is ${currency} ${minimum.toLocaleString()}.`;
                    }
                    message.className = 'deposit-message error';
                }
                amountInput?.focus();
                return;
            }

            if (submitButton) {
                submitButton.disabled = true;
                submitButton.textContent = 'Opening secure checkout…';
            }
            if (message) {
                message.textContent = 'Preparing your card payment. Your card details will be entered on Paystack.';
                message.className = 'deposit-message pending';
            }

            try {
                const response = await fetch(paystackDepositForm.dataset.initializeUrl, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
                    body: JSON.stringify({ amount })
                });
                const result = await response.json();
                if (!response.ok) throw new Error(result.error || 'Could not start card checkout.');
                const checkoutUrl = new URL(result.authorization_url || '');
                if (checkoutUrl.protocol !== 'https:' || checkoutUrl.hostname !== 'checkout.paystack.com') {
                    throw new Error('Paystack did not return a valid secure checkout link. Try again.');
                }
                window.location.assign(checkoutUrl.href);
            } catch (error) {
                if (message) {
                    message.textContent = error.message || 'Card checkout could not start. Try again.';
                    message.className = 'deposit-message error';
                }
                if (submitButton) {
                    submitButton.disabled = false;
                    submitButton.textContent = 'Try card checkout again';
                }
            }
        });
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
            const maxAttempts = 60;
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
                        showAgentFeeMessage('The 4-minute M-PESA confirmation window has ended. Check the request status; if you were charged, contact support with your receipt. This will not send another prompt.', 'pending');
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
            const feeLabel = agentFeeForm.dataset.feeLabel || 'the displayed program fee';
            showAgentFeeMessage(`Requesting an M-PESA prompt for ${feeLabel}…`, 'pending');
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
        const maxAttempts = 60;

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
                    history.replaceState(null, '', depositForm.dataset.pageUrl || '/recharge');
                    pendingPaymentId = 0;
                    depositForm.dataset.pendingPaymentId = '';
                    pollingPaymentId = 0;
                    setDepositLoading(button, false);
                    return;
                }

                if (attempts >= maxAttempts) {
                    pollingPaymentId = 0;
                    showDepositMessage('The 4-minute M-PESA confirmation window has ended. Check the request status; if you were charged, contact support with your receipt. This will not send another prompt.', 'pending');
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
