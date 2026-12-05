document.addEventListener('DOMContentLoaded', () => {
    const overviewGrid = document.querySelector('.dashboard-overview');
    if (overviewGrid) {
        const overviewCards = [...overviewGrid.querySelectorAll('.dashboard-overview-card')];
        const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

        if (reducedMotion || !('IntersectionObserver' in window)) {
            overviewCards.forEach((card) => card.classList.add('is-revealed'));
        } else {
            overviewGrid.classList.add('has-reveal');
            const revealObserver = new IntersectionObserver((entries, observer) => {
                entries.forEach((entry) => {
                    if (!entry.isIntersecting) return;
                    entry.target.classList.add('is-revealed');
                    observer.unobserve(entry.target);
                });
            }, { threshold: 0.12, rootMargin: '0px 0px -24px 0px' });

            overviewCards.forEach((card) => revealObserver.observe(card));
        }
    }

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
    const sidebarCollapseToggle = document.getElementById('sidebar-collapse-toggle');
    const dashboardLayout = sidebar?.closest('.dashboard-layout');
    const sidebarDesktopQuery = window.matchMedia('(min-width: 821px)');
    const sidebarCollapseStorageKey = 'skyview-sidebar-collapsed';
    let pendingPaymentId = 0;
    let pollingPaymentId = 0;
    const applyTheme = () => {
        const isDark = localStorage.getItem('theme') === 'dark';
        document.documentElement.classList.toggle('dark', isDark);
        body.classList.toggle('dark-mode', isDark);
        if (themeToggle) {
            const actionLabel = isDark ? 'Switch to light mode' : 'Switch to dark mode';
            themeToggle.setAttribute('aria-label', actionLabel);
            themeToggle.setAttribute('title', actionLabel);
            themeToggle.setAttribute('aria-pressed', String(isDark));
        }
    };

    const handleThemeToggle = () => {
        const nextTheme = body.classList.contains('dark-mode') ? 'light' : 'dark';
        localStorage.setItem('theme', nextTheme);
        applyTheme();
    };

    applyTheme();
    if (themeToggle) {
        themeToggle.addEventListener('click', handleThemeToggle);
    }

    const updateDrawerButton = (open) => {
        if (!menuButton) return;
        menuButton.setAttribute('aria-expanded', String(open));
        menuButton.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
    };

    const setMenuOpen = (open, { restoreFocus = true } = {}) => {
        body.classList.toggle('sidebar-open', open);
        updateDrawerButton(open);
        if (open) {
            window.requestAnimationFrame(() => (sidebarClose || sidebar?.querySelector('a.nav-link'))?.focus());
        } else if (restoreFocus && body.contains(menuButton)) {
            menuButton?.focus();
        }
    };

    if (menuButton && sidebar) {
        updateDrawerButton(false);
        menuButton.addEventListener('click', () => setMenuOpen(!body.classList.contains('sidebar-open')));
        sidebarClose?.addEventListener('click', () => setMenuOpen(false));
        sidebarBackdrop?.addEventListener('click', () => setMenuOpen(false));
        sidebar.querySelectorAll('a.nav-link').forEach((link) => {
            const label = link.querySelector('.nav-link-copy > span')?.textContent.trim()
                || link.querySelector(':scope > span:not(.nav-icon)')?.textContent.trim()
                || link.textContent.trim();
            if (label) {
                link.title = label;
                link.dataset.tooltip = label;
                link.setAttribute('aria-label', label);
            }
            if (link.classList.contains('active')) link.setAttribute('aria-current', 'page');
            link.addEventListener('click', () => setMenuOpen(false, { restoreFocus: false }));
        });

        const applyGroupState = (section, expanded) => {
            const trigger = section.querySelector(':scope > .nav-section-toggle');
            const listId = trigger?.getAttribute('aria-controls');
            const list = listId ? document.getElementById(listId) : null;
            section.classList.toggle('is-collapsed', !expanded);
            trigger?.setAttribute('aria-expanded', String(expanded));
            if (list) list.inert = !expanded;
        };

        sidebar.querySelectorAll('[data-nav-section]').forEach((section) => {
            const trigger = section.querySelector(':scope > .nav-section-toggle');
            const initiallyExpanded = trigger?.getAttribute('aria-expanded') === 'true';
            applyGroupState(section, initiallyExpanded);
            trigger?.addEventListener('click', () => {
                applyGroupState(section, trigger.getAttribute('aria-expanded') !== 'true');
            });
        });

        // This delegated handler also supports future nested groups by adding
        // data-submenu-toggle and aria-controls to their native button.
        sidebar.addEventListener('click', (event) => {
            const trigger = event.target.closest('[data-submenu-toggle]');
            if (!trigger || trigger.classList.contains('nav-section-toggle')) return;
            const list = document.getElementById(trigger.getAttribute('aria-controls'));
            if (!list) return;
            const expanded = trigger.getAttribute('aria-expanded') !== 'true';
            list.dataset.submenu = '';
            trigger.setAttribute('aria-expanded', String(expanded));
            list.inert = !expanded;
            list.classList.toggle('is-collapsed', !expanded);
        });

        const applyDesktopCollapse = () => {
            const storedCollapsed = localStorage.getItem(sidebarCollapseStorageKey) === 'true';
            const collapsed = sidebarDesktopQuery.matches && storedCollapsed;
            dashboardLayout?.classList.toggle('sidebar-collapsed', collapsed);
            sidebar.querySelectorAll('[data-nav-section]').forEach((section) => {
                const expanded = section.querySelector(':scope > .nav-section-toggle')?.getAttribute('aria-expanded') === 'true';
                const list = section.querySelector(':scope > .nav-section-list');
                if (list) list.inert = sidebarDesktopQuery.matches ? (!collapsed && !expanded) : !expanded;
            });
            if (sidebarCollapseToggle) {
                const label = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
                sidebarCollapseToggle.setAttribute('aria-label', label);
                sidebarCollapseToggle.setAttribute('title', label);
                sidebarCollapseToggle.setAttribute('aria-expanded', String(!collapsed));
            }
        };

        applyDesktopCollapse();
        sidebarCollapseToggle?.addEventListener('click', () => {
            const collapsed = !dashboardLayout?.classList.contains('sidebar-collapsed');
            localStorage.setItem(sidebarCollapseStorageKey, String(collapsed));
            applyDesktopCollapse();
        });

        sidebar.addEventListener('keydown', (event) => {
            if (event.key !== 'Tab' || !body.classList.contains('sidebar-open')) return;
            const focusable = [...sidebar.querySelectorAll('button:not([disabled]), a[href]')]
                .filter((element) => element.getClientRects().length > 0);
            if (!focusable.length) return;
            const first = focusable[0];
            const last = focusable[focusable.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        });

        sidebarDesktopQuery.addEventListener('change', () => {
            setMenuOpen(false, { restoreFocus: false });
            applyDesktopCollapse();
        });
        document.addEventListener('keydown', (event) => {
            if (event.key === 'Escape' && body.classList.contains('sidebar-open')) setMenuOpen(false);
        });
    }

    if (withdrawalFeedWindow && withdrawalFeedTrack) {
        const activitySequence = withdrawalFeedTrack.querySelector('[data-dashboard-activity-sequence]');
        const withdrawalRows = activitySequence?.querySelectorAll('.withdrawal-activity-row') || [];
        const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        let scrollingPaused = reducedMotion;

        const updateWithdrawalScrollButton = () => {
            withdrawalFeedTrack.classList.toggle('is-paused', scrollingPaused);
            if (withdrawalFeedToggle) {
                withdrawalFeedToggle.textContent = scrollingPaused ? 'Resume' : 'Pause';
                withdrawalFeedToggle.setAttribute('aria-pressed', String(scrollingPaused));
                withdrawalFeedToggle.hidden = reducedMotion;
            }
        };

        const updateWithdrawalScrollSpeed = () => {
            if (!activitySequence || !withdrawalRows.length) return;
            const sequenceHeight = activitySequence.getBoundingClientRect().height;
            const durationSeconds = Math.max(18, sequenceHeight / 20);
            withdrawalFeedTrack.style.setProperty('--dashboard-activity-duration', `${durationSeconds}s`);
        };

        if (activitySequence && withdrawalRows.length) {
            const repeatedSequence = activitySequence.cloneNode(true);
            repeatedSequence.removeAttribute('data-dashboard-activity-sequence');
            repeatedSequence.setAttribute('aria-hidden', 'true');
            repeatedSequence.querySelectorAll('[id]').forEach((element) => element.removeAttribute('id'));
            withdrawalFeedTrack.appendChild(repeatedSequence);
            withdrawalFeedTrack.classList.add('is-looping');
            updateWithdrawalScrollSpeed();
            if ('ResizeObserver' in window) {
                new ResizeObserver(updateWithdrawalScrollSpeed).observe(activitySequence);
            }
            withdrawalFeedToggle?.addEventListener('click', () => {
                scrollingPaused = !scrollingPaused;
                updateWithdrawalScrollButton();
            });
            document.addEventListener('visibilitychange', () => {
                withdrawalFeedTrack.classList.toggle('is-hidden-paused', document.hidden);
            });
        }
        updateWithdrawalScrollButton();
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
        const maxAttempts = 100;
        const pollIntervalMs = 10000;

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
                    pendingPaymentId = 0;
                    depositForm.dataset.pendingPaymentId = '';
                    pollingPaymentId = 0;
                    const pageUrl = depositForm.dataset.pageUrl || '/recharge';
                    window.location.assign(`${pageUrl}?attempt=${encodeURIComponent(payment.id || paymentId)}`);
                    return;
                }

                if (attempts >= maxAttempts) {
                    pollingPaymentId = 0;
                    showDepositMessage('We could not retrieve a confirmation within 15 minutes. Check the payment status before trying again; if you were charged, contact support with your payment reference.', 'error');
                    setDepositLoading(button, false, 'Check payment status');
                    return;
                }

                if (button) button.disabled = true;
                setTimeout(checkStatus, pollIntervalMs);
            } catch {
                if (attempts >= maxAttempts) {
                    pollingPaymentId = 0;
                    showDepositMessage('Payment status is temporarily unavailable. Check again to resume without sending another prompt.', 'error');
                    setDepositLoading(button, false, 'Check payment status');
                    return;
                }
                showDepositMessage('We temporarily could not check payment status. Retrying shortly.', 'error');
                setTimeout(checkStatus, pollIntervalMs);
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
