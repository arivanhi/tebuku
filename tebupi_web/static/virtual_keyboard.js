/* Top-Layer On-Screen Virtual Keyboard for TebuPi Kiosk (works inside & above <dialog>.showModal()) */
(function () {
    'use strict';

    const ELIGIBLE_TYPES = new Set(['text', 'password', 'search', 'number', 'tel', 'url', 'email', '']);
    const QWERTY_ROWS = [
        ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'],
        ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'],
        ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l'],
        ['SHIFT', 'z', 'x', 'c', 'v', 'b', 'n', 'm', 'BKSP'],
        ['SYM', ',', 'SPACE', '.', '-', '_', 'DONE']
    ];
    const SYMBOL_ROWS = [
        ['!', '@', '#', '$', '%', '^', '&', '*', '(', ')'],
        ['-', '_', '=', '+', '[', ']', '{', '}', '\\', '|'],
        [';', ':', '\'', '"', '<', '>', '/', '?', '~', '`'],
        ['ABC', ',', 'SPACE', '.', '@', '#', 'BKSP'],
        ['DONE']
    ];

    let activeEl = null;
    let mode = 'qwerty'; // 'qwerty' | 'symbols' | 'numpad'
    let shifted = false;
    let peekPassword = false;
    let vkbdEl = null;
    let paddedTarget = null;
    let originalPaddingBottom = '';

    function isEligibleInput(el) {
        if (!el || el.disabled || el.readOnly) return false;
        if (el.dataset && el.dataset.vkbd === 'off') return false;
        const tag = (el.tagName || '').toUpperCase();
        if (tag === 'TEXTAREA') return true;
        if (tag === 'INPUT') {
            const t = (el.getAttribute('type') || 'text').toLowerCase();
            return ELIGIBLE_TYPES.has(t);
        }
        return false;
    }

    function isNumericTarget(el) {
        if (!el) return false;
        const t = (el.getAttribute('type') || '').toLowerCase();
        const im = (el.getAttribute('inputmode') || '').toLowerCase();
        return t === 'number' || im === 'decimal' || im === 'numeric' || (el.dataset && el.dataset.vkbd === 'num');
    }

    function getFieldLabel(el) {
        if (!el) return 'Input';
        if (el.dataset && el.dataset.vkbdLabel) return el.dataset.vkbdLabel;
        if (el.id) {
            const lbl = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
            if (lbl) return lbl.textContent.trim().replace(/\s+/g, ' ').slice(0, 28);
        }
        if (el.placeholder) return el.placeholder.slice(0, 28);
        return el.name || 'Input Teks';
    }

    function setNativeValue(el, newValue) {
        const proto = el.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
        const desc = Object.getOwnPropertyDescriptor(proto, 'value');
        if (desc && desc.set) {
            desc.set.call(el, newValue);
        } else {
            el.value = newValue;
        }
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
    }

    function insertText(text) {
        if (!activeEl) return;
        const cur = String(activeEl.value || '');
        let start = cur.length;
        let end = cur.length;
        try {
            if (typeof activeEl.selectionStart === 'number') {
                start = activeEl.selectionStart;
                end = activeEl.selectionEnd;
            }
        } catch (_) {
            // <input type="number"> does not support selectionStart in Chromium
        }
        const next = cur.slice(0, start) + text + cur.slice(end);
        setNativeValue(activeEl, next);
        try {
            if (typeof activeEl.setSelectionRange === 'function' && activeEl.type !== 'number') {
                const pos = start + text.length;
                activeEl.setSelectionRange(pos, pos);
            }
        } catch (_) {}
        updatePreview();
    }

    function backspace() {
        if (!activeEl) return;
        const cur = String(activeEl.value || '');
        if (!cur.length) return;
        let start = cur.length;
        let end = cur.length;
        try {
            if (typeof activeEl.selectionStart === 'number' && activeEl.type !== 'number') {
                start = activeEl.selectionStart;
                end = activeEl.selectionEnd;
            }
        } catch (_) {}
        let next;
        let newPos;
        if (start !== end) {
            next = cur.slice(0, start) + cur.slice(end);
            newPos = start;
        } else if (start > 0) {
            next = cur.slice(0, start - 1) + cur.slice(end);
            newPos = start - 1;
        } else {
            return;
        }
        setNativeValue(activeEl, next);
        try {
            if (typeof activeEl.setSelectionRange === 'function' && activeEl.type !== 'number') {
                activeEl.setSelectionRange(newPos, newPos);
            }
        } catch (_) {}
        updatePreview();
    }

    function ensureElement() {
        if (vkbdEl) return vkbdEl;
        vkbdEl = document.createElement('div');
        vkbdEl.id = 'tebupi-vkbd';
        vkbdEl.setAttribute('popover', 'manual');
        vkbdEl.setAttribute('role', 'region');
        vkbdEl.setAttribute('aria-label', 'Keyboard Layar Sentuh');
        vkbdEl.addEventListener('pointerdown', function (e) {
            // Keep focus on the target input element so typing never blurs it
            e.preventDefault();
        });
        vkbdEl.addEventListener('mousedown', function (e) {
            e.preventDefault();
        });
        document.body.appendChild(vkbdEl);
        return vkbdEl;
    }

    function updatePreview() {
        if (!vkbdEl || !activeEl) return;
        const prev = vkbdEl.querySelector('.vkbd-preview');
        if (!prev) return;
        const val = String(activeEl.value || '');
        if (!val) {
            prev.innerHTML = '';
            const span = document.createElement('span');
            span.className = 'vkbd-preview-placeholder';
            span.textContent = activeEl.placeholder || 'Ketik di sini...';
            prev.appendChild(span);
            return;
        }
        const isPwd = (activeEl.getAttribute('type') || '').toLowerCase() === 'password' || activeEl.dataset.origType === 'password';
        prev.textContent = (isPwd && !peekPassword) ? '•'.repeat(val.length) : val;
    }

    function makeKeyButton(token) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'vkbd-key';

        let label = token;
        if (token === 'SHIFT') {
            label = shifted ? '⇧ HURUF BESAR' : '⇧ Shift';
            btn.classList.add('vkbd-wide');
            if (shifted) btn.classList.add('vkbd-active-mod');
        } else if (token === 'BKSP') {
            label = '⌫ Hapus';
            btn.classList.add('vkbd-wide');
        } else if (token === 'SYM') {
            label = '?123 / @#';
            btn.classList.add('vkbd-wide');
        } else if (token === 'ABC') {
            label = 'ABC';
            btn.classList.add('vkbd-wide');
        } else if (token === 'SPACE') {
            label = 'Spasi';
            btn.classList.add('vkbd-space');
        } else if (token === 'DONE') {
            label = 'Selesai ✓';
            btn.classList.add('vkbd-enter');
        } else if (token.length === 1 && mode === 'qwerty') {
            label = shifted ? token.toUpperCase() : token.toLowerCase();
        }
        btn.textContent = label;

        btn.addEventListener('click', function (e) {
            e.preventDefault();
            e.stopPropagation();
            if (!activeEl) return;
            if (token === 'SHIFT') {
                shifted = !shifted;
                renderKeyboard();
            } else if (token === 'SYM') {
                mode = 'symbols';
                renderKeyboard();
            } else if (token === 'ABC') {
                mode = 'qwerty';
                renderKeyboard();
            } else if (token === 'BKSP') {
                backspace();
            } else if (token === 'SPACE') {
                insertText(' ');
            } else if (token === 'DONE') {
                hideKeyboard(true);
            } else {
                const ch = (token.length === 1 && mode === 'qwerty') ? (shifted ? token.toUpperCase() : token.toLowerCase()) : token;
                insertText(ch);
                if (shifted && mode === 'qwerty') {
                    shifted = false;
                    renderKeyboard();
                }
            }
        });
        return btn;
    }

    function renderKeyboard() {
        const el = ensureElement();
        el.innerHTML = '';

        const wrap = document.createElement('div');
        wrap.className = 'vkbd-inner' + (mode === 'numpad' ? ' vkbd-numpad-wrap' : '');

        const topbar = document.createElement('div');
        topbar.className = 'vkbd-topbar';

        const lbl = document.createElement('span');
        lbl.className = 'vkbd-field-label';
        lbl.textContent = getFieldLabel(activeEl);
        topbar.appendChild(lbl);

        const prev = document.createElement('div');
        prev.className = 'vkbd-preview';
        topbar.appendChild(prev);

        const isPwd = activeEl && ((activeEl.getAttribute('type') || '').toLowerCase() === 'password' || activeEl.dataset.origType === 'password');
        if (isPwd) {
            const eyeBtn = document.createElement('button');
            eyeBtn.type = 'button';
            eyeBtn.className = 'vkbd-top-btn';
            eyeBtn.textContent = peekPassword ? 'Sembunyikan' : '👁 Lihat Sandi';
            eyeBtn.addEventListener('click', function (e) {
                e.preventDefault();
                peekPassword = !peekPassword;
                if (activeEl) {
                    if (!activeEl.dataset.origType) activeEl.dataset.origType = 'password';
                    activeEl.setAttribute('type', peekPassword ? 'text' : 'password');
                }
                renderKeyboard();
            });
            topbar.appendChild(eyeBtn);
        }

        if (activeEl && mode === 'numpad') {
            const abcSwitch = document.createElement('button');
            abcSwitch.type = 'button';
            abcSwitch.className = 'vkbd-top-btn';
            abcSwitch.textContent = 'ABC';
            abcSwitch.addEventListener('click', function (e) {
                e.preventDefault();
                mode = 'qwerty';
                renderKeyboard();
            });
            topbar.appendChild(abcSwitch);
        }

        const clrBtn = document.createElement('button');
        clrBtn.type = 'button';
        clrBtn.className = 'vkbd-top-btn';
        clrBtn.textContent = 'Bersihkan';
        clrBtn.addEventListener('click', function (e) {
            e.preventDefault();
            if (activeEl) {
                setNativeValue(activeEl, '');
                updatePreview();
            }
        });
        topbar.appendChild(clrBtn);

        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'vkbd-top-btn vkbd-done-btn';
        closeBtn.textContent = 'Tutup ✕';
        closeBtn.addEventListener('click', function (e) {
            e.preventDefault();
            hideKeyboard(true);
        });
        topbar.appendChild(closeBtn);
        wrap.appendChild(topbar);

        if (mode === 'numpad') {
            const grid = document.createElement('div');
            grid.className = 'vkbd-numpad-grid';
            const keys = ['7', '8', '9', 'BKSP', '4', '5', '6', '-', '1', '2', '3', '.', '0', '00', 'DONE', 'DONE2'];
            keys.forEach(function (k) {
                if (k === 'DONE2') return;
                const b = makeKeyButton(k);
                if (k === 'DONE') {
                    b.style.gridColumn = 'span 2';
                }
                grid.appendChild(b);
            });
            wrap.appendChild(grid);
        } else {
            const rowsBox = document.createElement('div');
            rowsBox.className = 'vkbd-rows';
            const sourceRows = mode === 'symbols' ? SYMBOL_ROWS : QWERTY_ROWS;
            sourceRows.forEach(function (row) {
                const rEl = document.createElement('div');
                rEl.className = 'vkbd-row';
                row.forEach(function (token) {
                    rEl.appendChild(makeKeyButton(token));
                });
                rowsBox.appendChild(rEl);
            });
            wrap.appendChild(rowsBox);
        }

        el.appendChild(wrap);
        updatePreview();
    }

    function promoteToTopLayer() {
        const el = ensureElement();
        // Top-layer placement does not escape a modal dialog's inert subtree.
        // Keep the keyboard inside the input's dialog before showing it.
        const host = (activeEl && activeEl.closest('dialog[open]')) || document.body;
        if (el.parentElement !== host) {
            if (typeof el.hidePopover === 'function' && el.matches(':popover-open')) {
                el.hidePopover();
            }
            host.appendChild(el);
        }
        if (typeof el.showPopover === 'function') {
            try {
                if (el.matches(':popover-open')) {
                    el.hidePopover();
                }
                el.showPopover();
                return;
            } catch (_) {}
        }
        // Fallback if Popover API unavailable
        el.classList.add('vkbd-fallback-open');
    }

    function applyScrollClearance(target) {
        clearScrollClearance();
        const dialog = target.closest('dialog[open]');
        paddedTarget = dialog || document.body;
        originalPaddingBottom = paddedTarget.style.paddingBottom || '';
        paddedTarget.style.paddingBottom = '260px';
        setTimeout(function () {
            try {
                target.scrollIntoView({ block: 'center', behavior: 'smooth' });
            } catch (_) {}
        }, 60);
    }

    function clearScrollClearance() {
        if (paddedTarget) {
            paddedTarget.style.paddingBottom = originalPaddingBottom;
            paddedTarget = null;
            originalPaddingBottom = '';
        }
    }

    function showForInput(target) {
        if (!isEligibleInput(target)) return;
        if (activeEl && activeEl !== target && activeEl.dataset && activeEl.dataset.origType === 'password') {
            activeEl.setAttribute('type', 'password');
        }
        activeEl = target;
        peekPassword = false;
        mode = isNumericTarget(target) ? 'numpad' : 'qwerty';
        shifted = false;
        renderKeyboard();
        promoteToTopLayer();
        applyScrollClearance(target);
    }

    function hideKeyboard(blurInput) {
        if (activeEl && activeEl.dataset && activeEl.dataset.origType === 'password') {
            activeEl.setAttribute('type', 'password');
            peekPassword = false;
        }
        if (blurInput && activeEl) {
            try { activeEl.blur(); } catch (_) {}
        }
        activeEl = null;
        clearScrollClearance();
        if (!vkbdEl) return;
        vkbdEl.classList.remove('vkbd-fallback-open');
        if (typeof vkbdEl.hidePopover === 'function') {
            try {
                if (vkbdEl.matches(':popover-open')) vkbdEl.hidePopover();
            } catch (_) {}
        }
    }

    function init() {
        ensureElement();
        document.addEventListener('focusin', function (e) {
            if (isEligibleInput(e.target)) {
                showForInput(e.target);
            }
        });
        document.addEventListener('click', function (e) {
            if (vkbdEl && vkbdEl.contains(e.target)) return;
            const input = e.target && e.target.closest ? e.target.closest('input, textarea') : null;
            if (input && isEligibleInput(input)) {
                showForInput(input);
                return;
            }
            if (activeEl && e.target !== activeEl) {
                hideKeyboard(false);
            }
        });
        // Close keyboard if an open <dialog> closes
        document.addEventListener('close', function () {
            hideKeyboard(false);
        }, true);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    window.TebuPiKeyboard = { showForInput: showForInput, hide: hideKeyboard };
})();
