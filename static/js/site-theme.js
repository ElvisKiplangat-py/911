document.addEventListener('DOMContentLoaded', () => {
    const toggles = document.querySelectorAll('[data-site-theme-toggle]');

    const applyTheme = () => {
        const isDark = localStorage.getItem('theme') === 'dark';
        document.documentElement.classList.toggle('dark', isDark);
        document.body.classList.toggle('dark-mode', isDark);
        toggles.forEach((toggle) => {
            const label = isDark ? 'Switch to light mode' : 'Switch to dark mode';
            toggle.setAttribute('aria-label', label);
            toggle.setAttribute('title', label);
            toggle.setAttribute('aria-pressed', String(isDark));
        });
    };

    applyTheme();
    toggles.forEach((toggle) => {
        toggle.addEventListener('click', () => {
            localStorage.setItem(
                'theme',
                document.documentElement.classList.contains('dark') ? 'light' : 'dark'
            );
            applyTheme();
        });
    });
});
