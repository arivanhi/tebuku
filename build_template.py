from pathlib import Path

source = Path('D:/tebu/reports/programTebu_snapshot/tebupi_web/templates/index.html')
target = Path(__file__).parent / 'tebupi_web/templates/index.html'
text = source.read_text(encoding='utf-8')
text = text.replace('Sistem Deteksi Kematangan Tebu (Django Edition)', 'Sistem Deteksi Kematangan Tebu')
text = text.replace('src="{% url \'video_feed\' %}?model={{ request.GET.model }}"',
                    'src="{% url \'video_feed\' %}{% if detection_enabled %}?model=tebu_maturity{% endif %}"')
start = text.index('                    <a href="{% url \'capture\' %}"')
end = text.index('                    {% if request.GET.model', start)
text = text[:start] + '''                    <form id="capture-form" method="post" action="{% url 'capture' %}">
                        {% csrf_token %}
                        <button type="submit" id="capture-button" class="btn primary">Capture Gambar</button>
                    </form>
''' + text[end:]
text = text.replace("{% if request.GET.model == 'tebu_maturity' %}", '{% if detection_enabled %}')
text = text.replace('<a href="?" class="btn secondary"', '<a href="?detection=off" class="btn secondary"')
anchor = '''                <button type="button" class="btn secondary btn-small" id="btn-exit-fullscreen" onclick="exitFullscreen()" style="display: none;">Exit Full Screen</button>'''
assert anchor in text
text = text.replace(anchor, anchor + '''
                <button type="button" class="btn secondary btn-small" id="btn-exit-kiosk" onclick="document.getElementById('exit-kiosk-modal').showModal()">Exit Kiosk</button>''')
anchor = '                <div class="action-buttons">'
text = text.replace(anchor, '''                <p id="model-state" aria-live="polite" style="min-height:1.5em;text-align:center;color:#cbd5e1;margin:8px 0;">{% if detection_enabled %}Menyiapkan deteksi...{% else %}Preview kamera{% endif %}</p>
''' + anchor)
anchor = '    <!-- Capture Result Modal -->'
text = text.replace(anchor, '''    <dialog id="exit-kiosk-modal" aria-labelledby="exit-kiosk-title" style="max-width:440px;width:calc(100% - 40px);">
        <div class="modal-content" style="align-items:stretch;">
            <h2 id="exit-kiosk-title">Keluar dari kiosk?</h2>
            <p style="color:#cbd5e1;">Jendela aplikasi akan ditutup dan layar desktop ditampilkan. Raspberry Pi tetap menyala.</p>
            <p id="exit-kiosk-error" role="alert" style="color:#fca5a5;"></p>
            <div style="display:flex;gap:12px;justify-content:flex-end;">
                <button type="button" class="btn secondary" autofocus onclick="document.getElementById('exit-kiosk-modal').close()">Tidak</button>
                <button type="button" class="btn primary" id="confirm-exit-kiosk" onclick="confirmExitKiosk()">Ya</button>
            </div>
        </div>
    </dialog>

''' + anchor)
text = text.replace('<div class="modal-result">{{ capture_result.detection_result }}</div>', '''<div class="modal-result">{{ capture_result.detection_result }}</div>
                <p style="color:#cbd5e1;font-size:0.9rem;">Hasil umur berlaku untuk satu foto/petak.</p>
                {% if capture_result.raw_image %}<a href="{{ capture_result.raw_image.url }}" target="_blank" rel="noopener" class="btn secondary">Lihat Foto Asli</a>{% endif %}''')
old = '''                }).then(() => {
                    showToast('Konfigurasi berhasil diterapkan secara live!');
                });'''
new = '''                }).then(async res => {
                    if (!res.ok) { const data = await res.json(); throw new Error(data.error || 'Konfigurasi gagal'); }
                    showToast('Konfigurasi berhasil diterapkan!');
                }).catch(error => showToast(error.message));'''
assert old in text
text = text.replace(old, new)
old_shutdown = '''            fetch("{% url 'shutdown' %}", {
                method: 'POST',
                headers: {
                    'X-CSRFToken': '{{ csrf_token }}'
                }
            });'''
new_shutdown = '''            fetch("{% url 'shutdown' %}", {
                method: 'POST',
                headers: {'X-CSRFToken': '{{ csrf_token }}'}
            }).then(async res => {
                if (!res.ok) { const data = await res.json(); throw new Error(data.error || 'Shutdown gagal'); }
            }).catch(error => showToast(error.message));'''
assert old_shutdown in text
text = text.replace(old_shutdown, new_shutdown)
anchor = '        // Fullscreen Logic'
script = '''        const captureForm = document.getElementById('capture-form');
        captureForm.addEventListener('submit', async event => {
            event.preventDefault();
            const button = document.getElementById('capture-button');
            if (button.disabled) return;
            button.disabled = true; button.innerText = 'Mengambil dan menganalisis...';
            try {
                const res = await fetch(captureForm.action, {method:'POST', body:new FormData(captureForm), headers:{'X-Requested-With':'XMLHttpRequest'}});
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'Capture gagal');
                window.location.assign(data.redirect);
            } catch (error) {
                showToast(error.message); button.disabled = false; button.innerText = 'Capture Gambar';
            }
        });

        async function confirmExitKiosk() {
            const button = document.getElementById('confirm-exit-kiosk');
            const errorText = document.getElementById('exit-kiosk-error');
            button.disabled = true; errorText.innerText = '';
            try {
                const res = await fetch("{% url 'exit_kiosk' %}", {method:'POST', headers:{'X-CSRFToken':'{{ csrf_token }}'}});
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'Gagal keluar dari kiosk');
                button.innerText = 'Menutup...';
            } catch (error) { errorText.innerText = error.message; button.disabled = false; }
        }

        async function updateModelState() {
            const label = document.getElementById('model-state');
            try {
                const res = await fetch("{% url 'model_status' %}", {cache:'no-store'});
                const data = await res.json();
                if (!res.ok) throw new Error(data.error || 'Layanan belum siap');
                if (data.capturing) label.innerText = 'Mengambil foto...';
                else if (data.camera_error) label.innerText = data.camera_error;
                {% if detection_enabled %}
                else if (data.model_error) label.innerText = data.model_error;
                else if (data.result) {
                    const result = data.result, age = result.age;
                    const description = !result.count ? 'Tebu tidak terdeteksi' : (!age || !age.accepted || age.mature === null ? 'Umur belum yakin' : (age.mature ? 'Matang (>1 tahun)' : 'Belum matang (<1 tahun)'));
                    label.innerText = description + ' | ' + result.count + ' kotak | ' + Math.round(result.total_ms) + ' ms';
                } else label.innerText = 'Menyiapkan deteksi...';
                {% else %}
                else label.innerText = 'Preview kamera';
                {% endif %}
            } catch (error) { label.innerText = error.message; }
        }
        updateModelState(); setInterval(updateModelState, 2000);

'''
text = text.replace(anchor, script + anchor)
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(text, encoding='utf-8', newline='\n')
print('Updated template prepared')
