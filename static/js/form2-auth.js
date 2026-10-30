const authForm = document.querySelector("form");
const authShell = document.querySelector(".auth-shell");
const turnstileEnabled = authForm?.dataset.turnstileEnabled === "true";
const passwordInput = document.getElementById("password");
const confirmPasswordInput = document.getElementById("confirmPassword");
const loginPasswordInput = document.querySelector("#loginSection input[name='password']");
const showLoginPassword = document.getElementById("showLoginPassword");
const passwordMessage = document.getElementById("password-message");
const errorElement = document.getElementById("passwordError");
const visualTitle = document.getElementById("visualTitle");
const visualText = document.getElementById("visualText");
const referralCodeInput = document.getElementById("referralCode");
const validateReferralButton = document.getElementById("validateReferral");
const referralMessage = document.getElementById("referralMessage");
let referralIsValid = false;
const referralOAuthLinks = document.querySelectorAll('a.google-signin[href*="section=register"]');
const visualMessages = {
    register: {
        title: "Your next step starts with Sky View.",
        text: "Access your wallet, rewards and account services through one convenient platform."
    },
    login: {
        title: "Welcome back to your wallet.",
        text: ""
    },
    forgot: {
        title: "Recover access securely.",
        text: "Reset your password and get back to your cashback wallet."
    }
};

document.querySelectorAll("a.google-signin").forEach(link => {
    const oauthUrl = new URL(link.href, window.location.href);
    const section = oauthUrl.searchParams.get("section") || "register";
    if (section !== "register" && !turnstileEnabled) return;

    link.addEventListener("click", event => {
        event.preventDefault();
        const phoneInput = document.getElementById("register-phone");
        const countryInput = document.getElementById("register-country");
        if (section === "register") {
            if (!phoneInput?.reportValidity()) return;
            if (!countryInput?.reportValidity()) return;
        }

        const token = authForm.querySelector('input[name="cf-turnstile-response"]')?.value || "";
        const status = document.querySelector(".turnstile-box [role='status']");
        if (turnstileEnabled && !token) {
            if (status) status.textContent = "Complete the security check before continuing with Google.";
            document.querySelector(".turnstile-box")?.scrollIntoView({ behavior: "smooth", block: "center" });
            return;
        }

        const oauthForm = document.createElement("form");
        oauthForm.method = "POST";
        oauthForm.action = oauthUrl.pathname;
        const fields = {
            csrf_token: authForm.querySelector('input[name="csrf_token"]')?.value || "",
            "cf-turnstile-response": token,
            section,
            referral_code: oauthUrl.searchParams.get("referral_code") || "",
            passport_invite: oauthUrl.searchParams.get("passport_invite") || "",
            phone: section === "register" ? phoneInput.value.trim() : "",
            country_code: section === "register" ? countryInput.value : ""
        };
        Object.entries(fields).forEach(([name, value]) => {
            const input = document.createElement("input");
            input.type = "hidden";
            input.name = name;
            input.value = value;
            oauthForm.appendChild(input);
        });
        document.body.appendChild(oauthForm);
        oauthForm.submit();
    });
});

    // SHOW SECTION LOGIC
    function showSection(section) {
    document.getElementById("formAction").value = section;
    authShell.classList.remove("auth-shell--mobile-home");
    authShell.classList.add("auth-shell--mobile-form");
    authShell.classList.toggle("auth-shell--login", section === "login");
    authShell.classList.toggle("auth-shell--forgot", section === "forgot");
    authShell.classList.toggle("auth-shell--register", section === "register");
    const sections = ["register", "login", "forgot"];
    
    sections.forEach(s => {
        const div = document.getElementById(s + "Section");
        const isCurrent = (s === section);
        div.style.display = isCurrent ? "block" : "none";

        // IMPORTANT FIX: Disable inputs in hidden sections 
        // This prevents the browser from sending 3 different "email" values
        const inputs = div.querySelectorAll("input, select, textarea");
        inputs.forEach(input => {
            if (isCurrent) {
                input.removeAttribute("disabled");
                if (input.dataset.optional !== "true" && input.type !== "checkbox") {
                    input.setAttribute("required", "required");
                }
            } else {
                input.setAttribute("disabled", "disabled"); // Browser will ignore these
                input.removeAttribute("required");
            }
        });
    });

    // Toggle footer visibility
    document.getElementById("registerFooter").style.display = (section === 'register') ? "block" : "none";

    if (section !== "login" && showLoginPassword && loginPasswordInput) {
        showLoginPassword.checked = false;
        loginPasswordInput.type = "password";
    }

    const message = visualMessages[section] || visualMessages.register;
    visualTitle.textContent = message.title;
    visualText.textContent = message.text;
    visualText.hidden = !message.text;
    window.scrollTo({ top: 0, behavior: "smooth" });
}

function showMobileHome() {
    authShell.classList.remove("auth-shell--mobile-form");
    authShell.classList.remove("auth-shell--login", "auth-shell--forgot", "auth-shell--register");
    authShell.classList.add("auth-shell--mobile-home");
    visualTitle.innerHTML = "Your next step starts with <span>Sky View.</span>";
    visualText.textContent = "Access your wallet, rewards and account services through one convenient platform.";
    visualText.hidden = false;
    window.scrollTo({ top: 0, behavior: "smooth" });
}

function resendEmailVerification() {
    const emailInput = document.querySelector("#loginSection input[name='email']");
    const passwordField = document.querySelector("#loginSection input[name='password']");
    const actionField = document.getElementById("formAction");
    passwordField.required = false;
    passwordField.disabled = true;
    actionField.value = "resend_verification";
    if (!authForm.reportValidity()) {
        passwordField.disabled = false;
        passwordField.required = true;
        actionField.value = "login";
        emailInput.focus();
        return;
    }
    authForm.requestSubmit();
}

function setReferralMessage(message, type) {
    if (!referralMessage) return;
    referralMessage.textContent = message;
    referralMessage.className = `referral-message ${type || ""}`.trim();
}

function syncReferralCodeToOAuthLinks() {
    const code = referralCodeInput ? referralCodeInput.value.trim() : "";
    referralOAuthLinks.forEach(link => {
        const url = new URL(link.href, window.location.href);
        if (code) {
            url.searchParams.set("referral_code", code);
        } else {
            url.searchParams.delete("referral_code");
        }
        link.href = url.toString();
    });
}

async function validateReferralCode() {
    if (!referralCodeInput || !validateReferralButton) return true;

    const code = referralCodeInput.value.trim();
    referralIsValid = false;

    if (!code) {
        setReferralMessage("Optional. Enter a code if someone invited you.", "");
        return true;
    }

    validateReferralButton.disabled = true;
    validateReferralButton.textContent = "Checking...";
    setReferralMessage("Checking referral code...", "");

    try {
        const url = `${referralCodeInput.dataset.validateUrl}?code=${encodeURIComponent(code)}`;
        const response = await fetch(url);
        const result = await response.json();

        if (!response.ok || !result.valid) {
            throw new Error(result.message || "Referral code is invalid.");
        }

        referralIsValid = true;
        referralCodeInput.value = result.code || code.toUpperCase();
        setReferralMessage(result.message || "Referral code is valid.", "success");
        return true;
    } catch (error) {
        setReferralMessage(error.message, "error");
        return false;
    } finally {
        validateReferralButton.disabled = false;
        validateReferralButton.textContent = "Validate";
    }
}

    // PASSWORD STRENGTH VALIDATION
    passwordInput.addEventListener("focus", () => passwordMessage.style.display = "block");
    passwordInput.addEventListener("keyup", () => {
        const val = passwordInput.value;
        const check = (id, regex) => {
            const el = document.getElementById(id);
            regex.test(val) ? el.classList.add("valid") : el.classList.remove("valid");
        };
        check("low", /[a-z]/);
        check("upp", /[A-Z]/);
        check("num", /[0-9]/);
        check("spec", /[@$!%*?&_#]/);
        check("len", /.{8,}/);

        validatePasswords(); // check confirm password live
    });

    // CONFIRM PASSWORD MATCH CHECK
    function validatePasswords() {
        const passwordVal = passwordInput.value;
        const confirmVal = confirmPasswordInput.value;

        if (confirmVal === "") {
            errorElement.textContent = "";
            return;
        }

        if (passwordVal !== confirmVal) {
            errorElement.textContent = "❌ Passwords do not match";
            errorElement.classList.add("error");
            errorElement.classList.remove("success");
        } else {
            errorElement.textContent = "✔ Passwords match";
            errorElement.classList.remove("error");
            errorElement.classList.add("success");
        }
    }
    authForm.addEventListener("submit", async function(e) {
    if (document.getElementById("password").value !== document.getElementById("confirmPassword").value &&
        document.getElementById("formAction").value === "register") {
        e.preventDefault();
        document.getElementById("passwordError").textContent = "Passwords do not match";
        document.getElementById("passwordError").classList.add("error");
        return;
    }

    if (document.getElementById("formAction").value === "register" &&
        referralCodeInput && referralCodeInput.value.trim() && !referralIsValid) {
        e.preventDefault();
        const isValid = await validateReferralCode();
        if (isValid) {
            syncReferralCodeToOAuthLinks();
            authForm.requestSubmit();
        }
    }
});

    confirmPasswordInput.addEventListener("keyup", validatePasswords);

    if (validateReferralButton) {
        validateReferralButton.addEventListener("click", validateReferralCode);
    }

    if (referralCodeInput) {
        referralCodeInput.addEventListener("input", () => {
            referralIsValid = false;
            syncReferralCodeToOAuthLinks();
            if (referralCodeInput.value.trim()) {
                setReferralMessage("Validate this referral code before creating your account.", "");
            } else {
                setReferralMessage("Optional. Enter a code if someone invited you.", "");
            }
        });
    }

    // TOGGLE PASSWORD VISIBILITY
    document.getElementById("togglePassword").addEventListener("click", function() {
        const type = passwordInput.type === "password" ? "text" : "password";
        passwordInput.type = type;
        this.textContent = type === "password" ? "Show" : "Hide";
    });

    if (showLoginPassword && loginPasswordInput) {
        showLoginPassword.addEventListener("change", () => {
            loginPasswordInput.type = showLoginPassword.checked ? "text" : "password";
        });
    }

// INITIALIZE THE FORM OR THE MOBILE LANDING VIEW
window.addEventListener("load", () => {
    const initialSection = authForm.dataset.initialSection || "register";
    const requestedSection = new URLSearchParams(window.location.search).get("next");
    const hasFeedback = Boolean(authForm.querySelector(".flash"));
    const pageParams = new URLSearchParams(window.location.search);
    const hasInvitation = authForm.dataset.hasInvitation === "true" || pageParams.has("referral_code") || pageParams.has("passport_invite");

    if (!requestedSection && !hasFeedback && !hasInvitation) {
        showSection("register");
        showMobileHome();
    } else {
        showSection(initialSection);
    }
    syncReferralCodeToOAuthLinks();
    if (referralCodeInput && referralCodeInput.value.trim()) {
        validateReferralCode();
    }
});
