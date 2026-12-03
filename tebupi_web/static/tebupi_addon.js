/* TebuPi BLE Add-On, Sample Form (1 vs Multi-Point Average), OV5640 Control, & Live IP Controller */
(function () {
    'use strict';

    let bleEventCursor = 0;
    let bleCursorInitialized = false;
    let samplePollTimer = null;
    let samplePollGeneration = 0;
    let samplePollRequest = null;
    let seenBleEvents = new Set();
    let activeSampleCaptureId = null;
    let npkSamples = [];
    let brixSamples = [];
    let brixCmdTimers = {};
    let lastBrixUserTouchMs = 0;

    function getCsrfToken() {
        if (window.TEBUPI_CSRF) return window.TEBUPI_CSRF;
        const input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        if (input && input.value) return input.value;
        const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    function notify(msg) {
        if (typeof window.showToast === 'function') {
            window.showToast(msg);
            return;
        }
        let box = document.getElementById('toast-container');
        if (!box) {
            box = document.createElement('div');
            box.id = 'toast-container';
            box.style.cssText = 'position:fixed;top:14px;right:14px;z-index:2147483000;display:flex;flex-direction:column;gap:8px;';
            document.body.appendChild(box);
        }
        const t = document.createElement('div');
        t.className = 'toast show';
        t.style.cssText = 'background:#0f172a;border:1px solid #10b981;color:#f8fafc;padding:10px 14px;border-radius:8px;box-shadow:0 6px 20px rgba(0,0,0,.45);font-size:0.88rem;';
        t.textContent = msg;
        box.appendChild(t);
        setTimeout(function () { t.remove(); }, 3000);
    }

    async function apiJson(url, options) {
        const opts = Object.assign({ credentials: 'same-origin', cache: 'no-store' }, options || {});
        opts.headers = Object.assign({}, opts.headers || {});
        if (opts.method && opts.method.toUpperCase() !== 'GET') {
            opts.headers['X-CSRFToken'] = getCsrfToken();
            if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
                opts.headers['Content-Type'] = 'application/json';
                opts.body = JSON.stringify(opts.body);
            }
        }
        const res = await fetch(url, opts);
        let data = {};
        try {
            data = await res.json();
        } catch (_) {}
        if (!res.ok) {
            throw new Error(data.error || ('Permintaan gagal (' + res.status + ')'));
        }
        return data;
    }

    // =========================================================================
    // 1. LIVE NETWORK IP & SSID BADGE
    // =========================================================================
    function applyNetworkData(net) {
        if (!net) return;
        const badge = document.getElementById('network-status-badge');
        if (badge) {
            if (net.connected && net.ip) {
                const label = net.ssid ? (net.ssid + ' · ' + net.ip) : ((net.interface || 'LAN') + ' · ' + net.ip);
                badge.textContent = 'IP: ' + label;
                badge.classList.add('net-online');
                badge.classList.remove('net-offline');
                badge.title = 'Terhubung (' + (net.interface || '') + ') — Buka http://' + net.ip + ':3000/ dari perangkat satu jaringan';
            } else {
                badge.textContent = 'Offline (Belum ada IP)';
                badge.classList.add('net-offline');
                badge.classList.remove('net-online');
                badge.title = 'Belum terhubung ke jaringan Wi-Fi/LAN';
            }
        }
        const wifiIpBox = document.getElementById('wifi-current-ip');
        if (wifiIpBox) {
            wifiIpBox.textContent = (net.connected && net.ip)
                ? ('Terhubung: ' + (net.ssid || net.interface || 'Jaringan') + ' — IP: ' + net.ip)
                : 'Status saat ini: Belum terhubung ke jaringan (Offline)';
        }
    }

    async function refreshNetworkStatus() {
        try {
            const net = await apiJson('/api/network/status');
            applyNetworkData(net);
        } catch (_) {}
    }

    // =========================================================================
    // 2. BLE STATUS, SCAN, CONNECT, & OV5640 CAMERA CONFIG SYNC
    // =========================================================================
    function updateBleBadgesAndCards(st) {
        if (!st || !st.devices) return;
        ['npk', 'brix'].forEach(function (role) {
            const d = st.devices[role] || {};
            const upper = role.toUpperCase();
            const pill = document.getElementById('ble-badge-' + role);
            if (pill) {
                pill.textContent = upper + ': ' + (d.connected ? 'OK' : (d.connecting ? 'CARI...' : 'WAIT'));
                pill.classList.toggle('ble-ok', !!d.connected);
                pill.classList.toggle('ble-wait', !d.connected);
            }
            const formConn = document.getElementById(role + '-form-ble-state');
            if (formConn) {
                formConn.textContent = d.connected
                    ? ('BLE Terhubung (' + (d.connected_address || d.connected_name || upper) + ')')
                    : (d.connecting ? 'Mencari sinyal BLE...' : 'BLE Belum Terhubung');
                formConn.className = 'sample-ble-pill ' + (d.connected ? 'ble-ok' : 'ble-wait');
            }
            const cardState = document.getElementById('cfg-ble-state-' + role);
            if (cardState) {
                let txt = d.connected
                    ? ('TERHUBUNG · ' + (d.connected_name || '') + ' [' + (d.connected_address || '-') + ']')
                    : (d.connecting ? 'Sedang menghubungkan otomatis...' : 'Belum terhubung (Menunggu alat menyala)');
                if (d.rssi !== null && d.rssi !== undefined && d.connected) {
                    txt += ' · RSSI ' + d.rssi + ' dBm';
                }
                if (d.last_error && !d.connected) {
                    txt += ' · ' + d.last_error;
                }
                cardState.textContent = txt;
                cardState.style.color = d.connected ? '#34d399' : '#fbbf24';
            }
            const targetInfo = document.getElementById('cfg-ble-target-' + role);
            if (targetInfo) {
                targetInfo.textContent = 'Target: ' + (d.target_address || ('Otomatis (' + (d.target_name || ('TEBUPI-' + upper)) + ')'))
                    + ' · Auto-Connect: ' + (d.auto_connect ? 'ON' : 'OFF');
            }
            const autoChk = document.getElementById('cfg-ble-autoconnect-' + role);
            if (autoChk && document.activeElement !== autoChk) {
                autoChk.checked = !!d.auto_connect;
            }
        });

        if (st.brix_config && (Date.now() - lastBrixUserTouchMs) > 1500) {
            syncBrixControlsFromDevice(st.brix_config);
        }
    }

    function setCtrlVal(id, val, spanId, formatter) {
        const el = document.getElementById(id);
        if (el && document.activeElement !== el) {
            if (el.type === 'checkbox') {
                el.checked = !!val;
            } else if (val !== undefined && val !== null) {
                el.value = String(val);
            }
        }
        if (spanId) {
            const sp = document.getElementById(spanId);
            if (sp && val !== undefined && val !== null) {
                sp.textContent = formatter ? formatter(val) : String(val);
            }
        }
    }

    function syncBrixControlsFromDevice(cfg) {
        setCtrlVal('brix-zoom', cfg.zoom, 'val-brix-zoom', function (v) { return Number(v).toFixed(2) + 'x'; });
        setCtrlVal('brix-panx', cfg.panx, 'val-brix-panx');
        setCtrlVal('brix-pany', cfg.pany, 'val-brix-pany');
        setCtrlVal('brix-aec', cfg.aec);
        setCtrlVal('brix-ae', cfg.ae, 'val-brix-ae');
        setCtrlVal('brix-exp', cfg.exp, 'val-brix-exp');
        setCtrlVal('brix-agc', cfg.agc);
        setCtrlVal('brix-gain', cfg.gain, 'val-brix-gain');
        setCtrlVal('brix-ceil', cfg.ceil, 'val-brix-ceil');
        setCtrlVal('brix-bright', cfg.br, 'val-brix-bright');
        setCtrlVal('brix-contrast', cfg.ct, 'val-brix-contrast');
        setCtrlVal('brix-sat', cfg.sat, 'val-brix-sat');
        setCtrlVal('brix-wb', cfg.wb);
        setCtrlVal('brix-vflip', cfg.vflip);
        setCtrlVal('brix-hmir', cfg.hmir);
        setCtrlVal('brix-inv', cfg.inv);
        setCtrlVal('brix-autoroi', cfg.autoroi);
        setCtrlVal('brix-rx0', cfg.rx0);
        setCtrlVal('brix-rx1', cfg.rx1);
        setCtrlVal('brix-y32', cfg.y32);
        setCtrlVal('brix-y0', cfg.y0);
        setCtrlVal('brix-thresh', cfg.thr, 'val-brix-thresh');
        const statusJson = document.getElementById('brix-cfg-summary');
        if (statusJson) {
            statusJson.textContent = 'Zoom ' + Number(cfg.zoom || 1.45).toFixed(2) + 'x · Pan(' + cfg.panx + ',' + cfg.pany + ') · Y32=' + cfg.y32 + ' · Y0=' + cfg.y0 + ' · AE=' + cfg.ae;
        }
    }

    async function refreshBleStatus() {
        try {
            const st = await apiJson('/api/ble/status');
            updateBleBadgesAndCards(st);
            return st;
        } catch (_) {
            return null;
        }
    }

    async function scanBleDevices() {
        const btn = document.getElementById('btn-ble-scan');
        const list = document.getElementById('ble-scan-list');
        if (btn) { btn.disabled = true; btn.textContent = 'Memindai BLE (4 dtk)...'; }
        if (list) { list.innerHTML = '<li style="padding:8px;color:#94a3b8;">Mencari perangkat BLE di sekitar Raspberry Pi...</li>'; }
        try {
            const data = await apiJson('/api/ble/scan', { method: 'POST', body: { timeout: 4.0 } });
            if (!list) return;
            list.innerHTML = '';
            const devs = data.devices || [];
            if (!devs.length) {
                list.innerHTML = '<li style="padding:8px;color:#fbbf24;">Tidak ada perangkat BLE terdeteksi. Pastikan add-on menyala.</li>';
                return;
            }
            devs.forEach(function (item) {
                const li = document.createElement('li');
                li.className = 'ble-scan-item';
                const info = document.createElement('div');
                const badge = item.matched_role ? (' [' + item.matched_role.toUpperCase() + ']') : '';
                info.innerHTML = '<strong>' + escapeHtml(item.name || item.address) + escapeHtml(badge) + '</strong>'
                    + '<div style="font-size:0.78rem;color:#94a3b8;">MAC: ' + escapeHtml(item.address)
                    + (item.rssi !== null && item.rssi !== undefined ? (' · RSSI ' + item.rssi + ' dBm') : '') + '</div>';

                const actions = document.createElement('div');
                actions.style.cssText = 'display:flex;gap:6px;flex-wrap:wrap;';

                if (!item.matched_role || item.matched_role === 'npk') {
                    const bNpk = document.createElement('button');
                    bNpk.type = 'button';
                    bNpk.className = 'btn primary btn-small';
                    bNpk.textContent = 'Set NPK';
                    bNpk.onclick = function () { connectBleRole('npk', item.address, true); };
                    actions.appendChild(bNpk);
                }
                if (!item.matched_role || item.matched_role === 'brix') {
                    const bBrix = document.createElement('button');
                    bBrix.type = 'button';
                    bBrix.className = 'btn primary btn-small';
                    bBrix.textContent = 'Set Brix';
                    bBrix.onclick = function () { connectBleRole('brix', item.address, true); };
                    actions.appendChild(bBrix);
                }
                li.appendChild(info);
                li.appendChild(actions);
                list.appendChild(li);
            });
        } catch (err) {
            if (list) list.innerHTML = '<li style="padding:8px;color:#fca5a5;">' + escapeHtml(err.message) + '</li>';
            notify(err.message);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = 'Scan Perangkat BLE'; }
        }
    }

    async function connectBleRole(role, address, autoConnect) {
        try {
            await apiJson('/api/ble/connect', {
                method: 'POST',
                body: { role: role, address: address, auto_connect: autoConnect !== false }
            });
            notify('Menghubungkan BLE ' + role.toUpperCase() + '...');
            setTimeout(refreshBleStatus, 900);
        } catch (err) {
            notify(err.message);
        }
    }

    async function disconnectBleRole(role) {
        try {
            await apiJson('/api/ble/disconnect', { method: 'POST', body: { role: role } });
            notify('Koneksi BLE ' + role.toUpperCase() + ' diputus.');
            refreshBleStatus();
        } catch (err) {
            notify(err.message);
        }
    }

    async function sendBleCommand(role, command, silent) {
        try {
            await apiJson('/api/ble/command', { method: 'POST', body: { role: role, command: command } });
            if (!silent) notify('Perintah ' + role.toUpperCase() + ' terkirim: ' + command);
            if (role === 'brix') {
                setTimeout(refreshBleStatus, 450);
            }
        } catch (err) {
            notify(err.message);
        }
    }

    function debouncedBrixParam(key, value, spanId, suffix) {
        lastBrixUserTouchMs = Date.now();
        if (spanId) {
            const sp = document.getElementById(spanId);
            if (sp) sp.textContent = value + (suffix || '');
        }
        clearTimeout(brixCmdTimers[key]);
        brixCmdTimers[key] = setTimeout(function () {
            sendBleCommand('brix', key + '=' + value, true);
        }, 280);
    }

    function applyBrixPair(cmdKey, idA, idB) {
        const a = document.getElementById(idA);
        const b = document.getElementById(idB);
        if (!a || !b || a.value === '' || b.value === '') {
            notify('Isi kedua nilai terlebih dahulu');
            return;
        }
        sendBleCommand('brix', cmdKey + '=' + a.value.trim() + ',' + b.value.trim(), false);
    }

    function openAddonConfigModal(tabName) {
        const modal = document.getElementById('addon-config-modal');
        if (!modal) return;
        if (!modal.open) modal.showModal();
        if (tabName) switchAddonTab(tabName);
        refreshBleStatus();
    }

    function switchAddonTab(tabName) {
        document.querySelectorAll('[data-addon-tab]').forEach(function (btn) {
            btn.classList.toggle('active-tab', btn.getAttribute('data-addon-tab') === tabName);
        });
        document.querySelectorAll('[data-addon-panel]').forEach(function (panel) {
            panel.hidden = panel.getAttribute('data-addon-panel') !== tabName;
        });
    }

    // =========================================================================
    // 3. SAMPLE DATA FORM (1 READING = DIRECT, >= 2 READINGS = AVERAGE)
    // =========================================================================
    function escapeHtml(str) {
        return String(str == null ? '' : str)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function avg(arr, key, digits) {
        const values = arr.map(function (it) { return optionalNumber(it[key]); }).filter(function (v) { return v !== null && Number.isFinite(v); });
        if (!values.length) return null;
        const sum = values.reduce(function (acc, value) { return acc + value; }, 0);
        const factor = Math.pow(10, digits === undefined ? 1 : digits);
        return Math.round((sum / values.length) * factor) / factor;
    }

    function optionalNumber(value) {
        return value === null || value === undefined || String(value).trim() === '' ? null : Number(value);
    }

    function metricLabel(value, unit) {
        return value === null || value === undefined ? '—' : value + (unit || '');
    }

    function renderNpkReadings() {
        const box = document.getElementById('npk-readings-box');
        if (!box) return;
        const count = npkSamples.length;
        if (count === 0) {
            box.innerHTML = '<div class="reading-empty">Belum ada data tanah masuk. Tekan tombol fisik pada <b>TEBUPI-NPK</b> (1x untuk tunggal, atau beberapa titik tanah untuk rata-rata).</div>';
            return;
        }

        let summary;
        let badgeHtml;
        if (count === 1) {
            const s = npkSamples[0];
            summary = { n: s.n, p: s.p, k: s.k, h: s.h, t: s.t, ec: s.ec, ph: s.ph };
            badgeHtml = '<span class="reading-mode-badge single">1 titik tanah (seq #' + escapeHtml(s.seq) + ') · Nilai langsung</span>';
        } else {
            summary = {
                n: avg(npkSamples, 'n', 1),
                p: avg(npkSamples, 'p', 1),
                k: avg(npkSamples, 'k', 1),
                h: avg(npkSamples, 'h', 1),
                t: avg(npkSamples, 't', 1),
                ec: avg(npkSamples, 'ec', 0),
                ph: avg(npkSamples, 'ph', 1),
            };
            badgeHtml = '<span class="reading-mode-badge averaged">Rata-rata dari ' + count + ' titik tanah</span>';
        }

        let chips = '<div class="sample-chips">';
        npkSamples.forEach(function (s, idx) {
            chips += '<span class="sample-chip">Titik #' + (idx + 1) + ' (seq #' + escapeHtml(s.seq) + '): '
                + 'N:' + s.n + ' P:' + s.p + ' K:' + s.k + ' · ' + metricLabel(s.h, '%') + ' · ' + metricLabel(s.t, '°C') + ' · pH ' + metricLabel(s.ph)
                + ' <button type="button" class="chip-del" data-del-npk="' + idx + '" aria-label="Hapus titik">&times;</button></span>';
        });
        chips += '</div>';

        box.innerHTML =
            '<div class="reading-header-row">' + badgeHtml
            + '<button type="button" class="btn secondary btn-tiny" id="btn-clear-npk">Reset Titik</button></div>'
            + '<div class="npk-metrics-grid">'
            + '<div class="metric-tile"><span>N (mg/kg)</span><strong>' + summary.n + '</strong></div>'
            + '<div class="metric-tile"><span>P (mg/kg)</span><strong>' + summary.p + '</strong></div>'
            + '<div class="metric-tile"><span>K (mg/kg)</span><strong>' + summary.k + '</strong></div>'
            + '<div class="metric-tile"><span>Lembap (%)</span><strong>' + metricLabel(summary.h, '%') + '</strong></div>'
            + '<div class="metric-tile"><span>Suhu (°C)</span><strong>' + metricLabel(summary.t, '°C') + '</strong></div>'
            + '<div class="metric-tile"><span>pH / EC</span><strong>' + metricLabel(summary.ph) + ' / ' + metricLabel(summary.ec) + '</strong></div>'
            + '</div>' + chips;

        box.querySelectorAll('[data-del-npk]').forEach(function (btn) {
            btn.onclick = function () {
                const i = parseInt(btn.getAttribute('data-del-npk'), 10);
                npkSamples.splice(i, 1);
                renderNpkReadings();
            };
        });
        const clr = document.getElementById('btn-clear-npk');
        if (clr) {
            clr.onclick = function () { npkSamples = []; renderNpkReadings(); };
        }
    }

    function renderBrixReadings() {
        const box = document.getElementById('brix-readings-box');
        if (!box) return;
        const count = brixSamples.length;
        if (count === 0) {
            box.innerHTML = '<div class="reading-empty">Belum ada data Brix masuk. Tekan tombol fisik pada <b>TEBUPI-BRIX</b> (1x untuk tunggal, atau batang bawah/tengah/atas untuk rata-rata).</div>';
            return;
        }

        let brixVal;
        let confVal;
        let badgeHtml;
        if (count === 1) {
            brixVal = brixSamples[0].brix;
            confVal = brixSamples[0].conf;
            badgeHtml = '<span class="reading-mode-badge single">1 bacaan (seq #' + escapeHtml(brixSamples[0].seq) + ') · Nilai langsung</span>';
        } else {
            brixVal = avg(brixSamples, 'brix', 1);
            confVal = avg(brixSamples, 'conf', 0);
            badgeHtml = '<span class="reading-mode-badge averaged">Rata-rata dari ' + count + ' bacaan Brix</span>';
        }

        let chips = '<div class="sample-chips">';
        brixSamples.forEach(function (s, idx) {
            chips += '<span class="sample-chip">#' + (idx + 1) + ' (seq #' + escapeHtml(s.seq) + '): <b>'
                + Number(s.brix).toFixed(1) + ' %Bx</b>'
                + (s.conf ? (' (' + s.conf + '%)') : '')
                + ' <button type="button" class="chip-del" data-del-brix="' + idx + '" aria-label="Hapus bacaan">&times;</button></span>';
        });
        chips += '</div>';

        box.innerHTML =
            '<div class="reading-header-row">' + badgeHtml
            + '<button type="button" class="btn secondary btn-tiny" id="btn-clear-brix">Reset Brix</button></div>'
            + '<div class="brix-highlight"><strong>' + Number(brixVal).toFixed(1) + ' <small>%Brix</small></strong>'
            + (confVal ? ('<span class="brix-conf">Keyakinan optik: ' + confVal + '%</span>') : '')
            + '</div>' + chips;

        box.querySelectorAll('[data-del-brix]').forEach(function (btn) {
            btn.onclick = function () {
                const i = parseInt(btn.getAttribute('data-del-brix'), 10);
                brixSamples.splice(i, 1);
                renderBrixReadings();
            };
        });
        const clr = document.getElementById('btn-clear-brix');
        if (clr) {
            clr.onclick = function () { brixSamples = []; renderBrixReadings(); };
        }
    }

    function loadSampleIntoForm(captureId, sampleObj) {
        activeSampleCaptureId = captureId;
        const s = sampleObj || {};
        const vEl = document.getElementById('input-varietas');
        const lEl = document.getElementById('input-lebar-tanah');
        const cEl = document.getElementById('input-catatan');
        if (vEl) vEl.value = s.varietas || '';
        if (lEl) lEl.value = (s.lebar_tanah_m !== null && s.lebar_tanah_m !== undefined) ? String(s.lebar_tanah_m) : '';
        if (cEl) cEl.value = s.catatan || '';

        npkSamples = (s.npk && Array.isArray(s.npk.samples)) ? s.npk.samples.map(function (it) {
            return {
                seq: it.seq || 1,
                n: Number(it.n || 0),
                p: Number(it.p || 0),
                k: Number(it.k || 0),
                h: optionalNumber(it.h !== undefined ? it.h : it.humidity),
                t: optionalNumber(it.t !== undefined ? it.t : it.temperature),
                ec: optionalNumber(it.ec),
                ph: optionalNumber(it.ph),
                source: it.source || 'unknown',
                at: it.at || ''
            };
        }) : [];

        brixSamples = (s.brix && Array.isArray(s.brix.samples)) ? s.brix.samples.map(function (it) {
            return {
                seq: it.seq || 1,
                brix: Number(it.brix || 0),
                conf: optionalNumber(it.conf),
                source: it.source || 'unknown',
                edge_y: it.edge_y,
                lum: it.lum,
                at: it.at || ''
            };
        }) : [];

        renderNpkReadings();
        renderBrixReadings();
        startSampleBlePolling();
    }

    async function startSampleBlePolling() {
        stopSampleBlePolling();
        const generation = samplePollGeneration;
        bleCursorInitialized = false;
        seenBleEvents = new Set();
        // Record baseline event_id at the exact moment the form opens so old button presses don't leak in
        const st = await refreshBleStatus();
        if (generation !== samplePollGeneration) return;
        if (st && typeof st.latest_event_id === 'number') {
            bleEventCursor = st.latest_event_id;
            bleCursorInitialized = true;
        }
        samplePollTimer = setInterval(pollIncomingBleEvents, 650);
    }

    function stopSampleBlePolling() {
        samplePollGeneration += 1;
        if (samplePollTimer) {
            clearInterval(samplePollTimer);
            samplePollTimer = null;
        }
    }

    async function pollIncomingBleEvents() {
        if (!activeSampleCaptureId || samplePollRequest) return;
        const request = {generation: samplePollGeneration, captureId: activeSampleCaptureId};
        samplePollRequest = request;
        try {
            if (!bleCursorInitialized) {
                const status = await refreshBleStatus();
                if (request.generation === samplePollGeneration && status && typeof status.latest_event_id === 'number') {
                    bleEventCursor = status.latest_event_id;
                    bleCursorInitialized = true;
                }
                return;
            }
            const data = await apiJson('/api/ble/events?after=' + bleEventCursor);
            if (request.generation !== samplePollGeneration || request.captureId !== activeSampleCaptureId) return;
            const events = data.events || [];
            events.forEach(function (ev) {
                if (!Number.isInteger(ev.event_id) || ev.event_id <= bleEventCursor || seenBleEvents.has(ev.event_id)) return;
                seenBleEvents.add(ev.event_id);
                const p = ev.payload || {};
                if (ev.device === 'npk') {
                    npkSamples.push({
                        seq: p.seq,
                        n: p.n,
                        p: p.p,
                        k: p.k,
                        h: p.h,
                        t: p.t,
                        ec: p.ec,
                        ph: p.ph,
                        source: 'ble',
                        at: ev.received_at || ''
                    });
                    renderNpkReadings();
                    notify('Data NPK masuk (seq #' + p.seq + ' · Titik ke-' + npkSamples.length + ')');
                } else if (ev.device === 'brix') {
                    brixSamples.push({
                        seq: p.seq,
                        brix: p.brix,
                        conf: optionalNumber(p.conf),
                        edge_y: p.edge_y,
                        lum: p.lum,
                        source: 'ble',
                        at: ev.received_at || ''
                    });
                    renderBrixReadings();
                    notify('Data Brix masuk: ' + Number(p.brix).toFixed(1) + ' %Bx (seq #' + p.seq + ')');
                }
            });
            if (typeof data.latest_event_id === 'number' && data.latest_event_id > bleEventCursor) {
                bleEventCursor = data.latest_event_id;
            }
        } catch (_) {
        } finally {
            if (samplePollRequest === request) samplePollRequest = null;
        }
    }

    function addManualNpkFromInputs() {
        const getV = function (id) { return document.getElementById(id) ? document.getElementById(id).value.trim() : ''; };
        const n = parseFloat(getV('man-npk-n'));
        const p = parseFloat(getV('man-npk-p'));
        const k = parseFloat(getV('man-npk-k'));
        const h = optionalNumber(getV('man-npk-h'));
        const t = optionalNumber(getV('man-npk-t'));
        const ph = optionalNumber(getV('man-npk-ph'));
        const ec = optionalNumber(getV('man-npk-ec'));
        if (isNaN(n) || isNaN(p) || isNaN(k)) {
            notify('Isi minimal nilai N, P, dan K');
            return;
        }
        if ([h, t, ph, ec].some(function (v) { return v !== null && !Number.isFinite(v); })) {
            notify('Nilai parameter tanah tidak valid');
            return;
        }
        npkSamples.push({
            seq: npkSamples.length + 1,
            n: n, p: p, k: k, h: h, t: t, ph: ph, ec: ec === null ? null : Math.round(ec),
            source: 'manual',
            at: new Date().toISOString()
        });
        renderNpkReadings();
        const box = document.getElementById('manual-npk-drawer');
        if (box) box.hidden = true;
    }

    function addManualBrixFromInput() {
        const el = document.getElementById('man-brix-val');
        if (!el) return;
        const val = parseFloat(el.value.trim().replace(',', '.'));
        if (isNaN(val) || val < 0 || val > 100) {
            notify('Masukkan nilai % Brix yang valid (0 - 100)');
            return;
        }
        brixSamples.push({
            seq: brixSamples.length + 1,
            brix: Math.round(val * 10) / 10,
            conf: null,
            source: 'manual',
            at: new Date().toISOString()
        });
        el.value = '';
        renderBrixReadings();
        const box = document.getElementById('manual-brix-drawer');
        if (box) box.hidden = true;
    }

    async function submitSampleForm(onSavedCallback) {
        if (!activeSampleCaptureId) return;
        const btn = document.getElementById('btn-save-sample');
        const vEl = document.getElementById('input-varietas');
        const lEl = document.getElementById('input-lebar-tanah');
        const cEl = document.getElementById('input-catatan');
        const payload = {
            varietas: vEl ? vEl.value.trim() : '',
            lebar_tanah_m: lEl ? lEl.value.trim() : '',
            catatan: cEl ? cEl.value.trim() : '',
            npk_samples: npkSamples,
            brix_samples: brixSamples
        };
        if (btn) { btn.disabled = true; btn.textContent = 'Menyimpan...'; }
        try {
            const res = await apiJson('/api/capture/' + activeSampleCaptureId + '/sample', {
                method: 'POST',
                body: payload
            });
            notify('Data sampel #' + activeSampleCaptureId + ' berhasil disimpan!');
            if (typeof onSavedCallback === 'function') {
                onSavedCallback(res);
            } else {
                const capModal = document.getElementById('capture-modal');
                if (capModal && capModal.open) capModal.close();
            }
        } catch (err) {
            notify(err.message);
        } finally {
            if (btn) { btn.disabled = false; btn.textContent = 'Simpan Data Sampel'; }
        }
    }

    async function openArchiveSampleEditor(captureId) {
        const modal = document.getElementById('archive-sample-modal');
        if (!modal) return;
        try {
            const data = await apiJson('/api/capture/' + captureId + '/sample');
            const title = document.getElementById('archive-sample-title');
            if (title) title.textContent = 'Data Sampel #' + data.id + ' · ' + (data.detection_result || 'Tanpa deteksi');
            const img = document.getElementById('archive-sample-preview');
            if (img && data.image_url) img.src = data.image_url;
            modal.showModal();
            loadSampleIntoForm(data.id, data.sample || {});
        } catch (err) {
            notify(err.message);
        }
    }

    function init() {
        refreshNetworkStatus();
        refreshBleStatus();
        setInterval(refreshNetworkStatus, 5000);
        setInterval(refreshBleStatus, 3500);

        const capModal = document.getElementById('capture-modal');
        if (capModal) {
            capModal.addEventListener('close', stopSampleBlePolling);
            if (window.INITIAL_CAPTURE_ID) {
                loadSampleIntoForm(window.INITIAL_CAPTURE_ID, window.INITIAL_CAPTURE_SAMPLE || {});
            }
        }
        const archModal = document.getElementById('archive-sample-modal');
        if (archModal) {
            archModal.addEventListener('close', stopSampleBlePolling);
        }

        const sampleForm = document.getElementById('sample-data-form');
        if (sampleForm) {
            sampleForm.addEventListener('submit', function (e) {
                e.preventDefault();
                submitSampleForm(window.ON_SAMPLE_SAVED || null);
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    window.TebuPiAddon = {
        refreshNetworkStatus: refreshNetworkStatus,
        applyNetworkData: applyNetworkData,
        refreshBleStatus: refreshBleStatus,
        scanBleDevices: scanBleDevices,
        connectBleRole: connectBleRole,
        disconnectBleRole: disconnectBleRole,
        sendBleCommand: sendBleCommand,
        debouncedBrixParam: debouncedBrixParam,
        applyBrixPair: applyBrixPair,
        openAddonConfigModal: openAddonConfigModal,
        switchAddonTab: switchAddonTab,
        loadSampleIntoForm: loadSampleIntoForm,
        openArchiveSampleEditor: openArchiveSampleEditor,
        addManualNpkFromInputs: addManualNpkFromInputs,
        addManualBrixFromInput: addManualBrixFromInput
    };
})();
