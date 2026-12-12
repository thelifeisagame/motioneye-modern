(function () {
    'use strict';

    var STORAGE_KEY = 'motioneye.theme';

    function getTheme() {
        try {
            var saved = localStorage.getItem(STORAGE_KEY);
            if (saved === 'light' || saved === 'dark') {
                return saved;
            }
        }
        catch (e) {
            /* localStorage may be unavailable */
        }
        return 'dark';
    }

    function applyTheme(theme) {
        var resolved = theme === 'light' ? 'light' : 'dark';
        document.documentElement.setAttribute('data-theme', resolved);

        var meta = document.querySelector('meta[name="theme-color"]');
        if (meta) {
            meta.setAttribute('content', resolved === 'light' ? '#ffffff' : '#0f1522');
        }

        var btn = document.getElementById('themeToggleButton');
        if (btn) {
            btn.setAttribute('data-theme-state', resolved);
            btn.setAttribute(
                'aria-label',
                resolved === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'
            );
        }

        return resolved;
    }

    function setTheme(theme) {
        var resolved = applyTheme(theme);
        try {
            localStorage.setItem(STORAGE_KEY, resolved);
        }
        catch (e) {
            /* ignore storage errors */
        }
        return resolved;
    }

    function toggleTheme() {
        var current = document.documentElement.getAttribute('data-theme') || getTheme();
        return setTheme(current === 'dark' ? 'light' : 'dark');
    }

    /* Apply immediately before first paint to prevent FOUC */
    applyTheme(getTheme());

    window.motionEyeTheme = {
        get: getTheme,
        set: setTheme,
        toggle: toggleTheme,
        apply: applyTheme
    };
})();
