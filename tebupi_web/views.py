import base64
from datetime import datetime, timezone as dt_timezone
import io
import json
import logging
import os
from pathlib import Path
import shlex
import signal
import subprocess
import threading
import uuid

from django.conf import settings
from django.contrib import messages
from django.core import signing
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from archive_spool import spool_root

from . import backend, ble_client
from .archive import health as archive_health, ingest_event, archive_lock
from .deletion import publish_job, run_job
from .models import CaptureHistory
from .network_info import get_network_status
from .readiness import database_ready
from .results import result_text
from .sample_data import normalize_sample_payload, serialize_capture_record, write_samples_csv

LOG = logging.getLogger(__name__)
DEFAULT_CONFIG = {'contrast': 1.0, 'brightness': 0.0, 'zoom': 1.0, 'focus': 0.0}
EXPORTS_DIR = Path(settings.BASE_DIR) / 'exports'


def _parse_json_or_post(request) -> dict:
    ctype = (request.content_type or '').lower()
    if 'application/json' in ctype:
        try:
            body = json.loads(request.body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError('Format JSON tidak valid') from exc
        if not isinstance(body, dict):
            raise ValueError('Payload JSON harus berupa objek')
        return body
    return request.POST.dict()


@never_cache
@require_GET
def application_health(request):
    ready = database_ready()
    response = JsonResponse({'status': 'ready' if ready else 'starting'}, status=200 if ready else 503)
    if not ready:
        response['Retry-After'] = '2'
    return response


def local_control(request):
    # Power, network and kiosk controls are available on the Pi screen only.
    return request.META.get('REMOTE_ADDR') in {'127.0.0.1', '::1'}


def index_redirect(request):
    return redirect('/')


@require_GET
def index(request):
    show_splash = not request.session.get('has_seen_splash', False)
    request.session['has_seen_splash'] = True
    try:
        state = backend.call('/status')
    except backend.BackendError as exc:
        state = {'config': DEFAULT_CONFIG.copy(), 'camera_error': str(exc)}
    context = {
        'config': state['config'],
        'show_splash': show_splash,
        'detection_enabled': False,
        'demo_mode': False,
        'local_controls': local_control(request),
        'camera_error': state.get('camera_error'),
        'network_info': get_network_status(),
    }
    last_id = request.session.pop('last_capture_id', None)
    if last_id:
        cap = CaptureHistory.objects.filter(id=last_id).first()
        context['capture_result'] = cap
        if cap is not None:
            context['capture_sample_json'] = json.dumps(cap.review_labels or {}, ensure_ascii=False)
    return render(request, 'index.html', context)


@require_POST
def update_config(request):
    try:
        backend.call('/config', {k: request.POST.get(k, v) for k, v in DEFAULT_CONFIG.items()})
    except backend.BackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return HttpResponse(status=204)
    return index_redirect(request)


@require_POST
def capture_image(request):
    capture = None
    try:
        data = backend.call('/capture', {}, timeout=120)
        if data.get('archive_event_id'):
            capture = ingest_event(data['archive_event_id'])
        else:
            # Compatibility during staged rollout with an older camera service.
            capture = CaptureHistory(
                detection_result=result_text(data['result']),
                config_snapshot=data['config'],
                inference_result={**data['result'], 'model_version': data['model_version']},
            )
            name = f'capture_{uuid.uuid4().hex}.jpg'
            capture.raw_image.save(name, ContentFile(base64.b64decode(data['raw_jpeg'], validate=True)), save=False)
            capture.image.save(name, ContentFile(base64.b64decode(data['annotated_jpeg'], validate=True)), save=False)
            with transaction.atomic():
                capture.save()
    except Exception as exc:
        if capture is not None and not capture.pk:
            for field in (capture.raw_image, capture.image):
                if field and field.name:
                    field.delete(save=False)
        LOG.exception('Capture/save failed')
        message = str(exc) if isinstance(exc, backend.BackendError) else 'Foto gagal diproses atau disimpan'
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'error': message}, status=exc.code if isinstance(exc, backend.BackendError) else 503)
        messages.error(request, message)
        return index_redirect(request)
    request.session['last_capture_id'] = capture.id
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'status': 'ok', 'redirect': '/', 'capture_id': capture.id})
    return index_redirect(request)


@never_cache
@require_http_methods(['GET', 'POST'])
def capture_sample(request, capture_id: int):
    row = CaptureHistory.objects.filter(id=capture_id).first()
    if row is None:
        return JsonResponse({'error': 'Data capture tidak ditemukan'}, status=404)

    if request.method == 'GET':
        inf = row.inference_result if isinstance(row.inference_result, dict) else {}
        return JsonResponse({
            'id': row.id,
            'detection_result': row.detection_result or '',
            'detected_count': inf.get('count', 0),
            'review_status': row.review_status,
            'image_url': row.image.url if row.image else '',
            'raw_image_url': row.raw_image.url if row.raw_image else '',
            'sample': row.review_labels if isinstance(row.review_labels, dict) else {},
        })

    try:
        payload = _parse_json_or_post(request)
        normalized = normalize_sample_payload(payload)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)

    with archive_lock(spool_root()), transaction.atomic():
        row = CaptureHistory.objects.select_for_update().filter(id=capture_id).first()
        if row is None:
            return JsonResponse({'error': 'Data capture tidak ditemukan'}, status=404)
        row.review_labels = normalized
        row.review_status = 'verified'
        row.save(update_fields=['review_labels', 'review_status'])

    return JsonResponse({
        'status': 'ok',
        'id': row.id,
        'review_status': row.review_status,
        'sample': normalized,
    })


@require_GET
def video_feed(request):
    response = StreamingHttpResponse(backend.stream(False), content_type='multipart/x-mixed-replace; boundary=frame')
    response['Cache-Control'] = 'no-store'
    return response


@never_cache
@require_GET
def model_status(request):
    try:
        data = backend.call('/status')
        data['archive'] = archive_health()
        return JsonResponse(data)
    except backend.BackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


@never_cache
@require_GET
def network_status(request):
    return JsonResponse(get_network_status())


@never_cache
@require_GET
def ble_status(request):
    try:
        return JsonResponse(ble_client.call('/status', timeout=5.0))
    except ble_client.BleBackendError as exc:
        return JsonResponse({'error': str(exc), 'adapter_ready': False, 'devices': {}}, status=exc.code)


@never_cache
@require_GET
def ble_events(request):
    after = request.GET.get('after', '0')
    try:
        after_int = max(0, int(after))
    except ValueError:
        return JsonResponse({'error': 'Parameter after tidak valid'}, status=400)
    try:
        return JsonResponse(ble_client.call(f'/events?after={after_int}', timeout=5.0))
    except ble_client.BleBackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


@require_POST
def ble_scan(request):
    try:
        payload = _parse_json_or_post(request)
        timeout = float(payload.get('timeout', 4.0))
        return JsonResponse(ble_client.call('/scan', {'timeout': timeout}, timeout=timeout + 9.0))
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except ble_client.BleBackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


@require_POST
def ble_connect(request):
    try:
        payload = _parse_json_or_post(request)
        role = str(payload.get('role', '')).strip().lower()
        address = payload.get('address')
        auto_connect = payload.get('auto_connect', True)
        if isinstance(auto_connect, str):
            auto_connect = auto_connect.lower() not in ('0', 'false', 'no')
        return JsonResponse(ble_client.call('/connect', {
            'role': role,
            'address': address,
            'auto_connect': bool(auto_connect),
        }, timeout=8.0))
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except ble_client.BleBackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


@require_POST
def ble_disconnect(request):
    try:
        payload = _parse_json_or_post(request)
        role = str(payload.get('role', '')).strip().lower()
        return JsonResponse(ble_client.call('/disconnect', {'role': role}, timeout=8.0))
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except ble_client.BleBackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


@require_POST
def ble_command(request):
    try:
        payload = _parse_json_or_post(request)
        role = str(payload.get('role', '')).strip().lower()
        command = str(payload.get('command', '')).strip()
        return JsonResponse(ble_client.call('/command', {'role': role, 'command': command}, timeout=8.0))
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except ble_client.BleBackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


def _filtered_archive_queryset(raw_source: str):
    source = raw_source if raw_source in ('capture', 'live', 'verified') else 'all'
    items = CaptureHistory.objects.order_by('-id')
    if source in ('capture', 'live'):
        items = items.filter(source=source)
    elif source == 'verified':
        items = items.filter(review_status='verified')
    return source, items


@require_GET
def dataset_archive(request):
    source, items = _filtered_archive_queryset(request.GET.get('source', 'all'))
    page = Paginator(items, 24).get_page(request.GET.get('page'))
    return render(request, 'dataset_archive.html', {
        'page': page,
        'source': source,
        'archive': archive_health(),
        'all_count': CaptureHistory.objects.count(),
        'verified_count': CaptureHistory.objects.filter(review_status='verified').count(),
        'network_info': get_network_status(),
    })


def _maybe_save_local_export(request, filename: str, content_bytes: bytes) -> str | None:
    if not local_control(request):
        return None
    try:
        EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        target = EXPORTS_DIR / filename
        target.write_bytes(content_bytes)
        return str(target)
    except OSError as exc:
        LOG.warning('Could not write local export copy: %s', exc)
        return None


@require_GET
def export_dataset_csv(request):
    source, items = _filtered_archive_queryset(request.GET.get('source', 'all'))
    buf = io.StringIO()
    write_samples_csv(items.iterator(), buf)
    payload = buf.getvalue().encode('utf-8-sig')
    stamp = datetime.now(dt_timezone.utc).strftime('%Y%m%d_%H%M%S')
    filename = f'tebupi_dataset_{source}_{stamp}.csv'
    saved_path = _maybe_save_local_export(request, filename, payload)
    response = HttpResponse(payload, content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    if saved_path:
        response['X-TebuPi-Saved-Path'] = saved_path
    return response


@require_GET
def export_dataset_json(request):
    source, items = _filtered_archive_queryset(request.GET.get('source', 'all'))
    records = [serialize_capture_record(row) for row in items.iterator()]
    stamp = datetime.now(dt_timezone.utc).strftime('%Y%m%d_%H%M%S')
    filename = f'tebupi_dataset_{source}_{stamp}.json'
    body = json.dumps({
        'exported_at': datetime.now(dt_timezone.utc).isoformat(),
        'filter': source,
        'count': len(records),
        'records': records,
    }, ensure_ascii=False, indent=2).encode('utf-8')
    saved_path = _maybe_save_local_export(request, filename, body)
    response = HttpResponse(body, content_type='application/json; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    if saved_path:
        response['X-TebuPi-Saved-Path'] = saved_path
    return response


@require_GET
def demo(request):
    return render(request, 'demo.html', {
        'demo_mode': True,
        'detection_enabled': True,
        'config': DEFAULT_CONFIG.copy(),
        'show_splash': False,
        'local_controls': local_control(request),
        'network_info': get_network_status(),
    })


@require_POST
def demo_detect(request):
    sample = request.POST.get('sample', 'young')
    if sample not in ('young', 'mature'):
        return JsonResponse({'error': 'Contoh tidak valid'}, status=400)
    payload = {'sample': sample}
    try:
        if 'config' in request.POST:
            payload['config'] = json.loads(request.POST['config'])
            if not isinstance(payload['config'], dict):
                raise ValueError()
        if 'detection' in request.POST:
            if request.POST['detection'] not in ('0', '1'):
                raise ValueError()
            payload['detection'] = request.POST['detection'] == '1'
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Konfigurasi demo tidak valid'}, status=400)
    try:
        data = backend.call('/demo', payload, timeout=120)
        data['description'] = result_text(data['result']) if data['result'] else 'Preview gambar contoh'
        return JsonResponse(data)
    except backend.BackendError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.code)


@require_POST
def archive_delete_plan(request):
    scope = request.POST.get('scope')
    if scope == 'all':
        upper = CaptureHistory.objects.order_by('-id').values_list('id', flat=True).first() or 0
        plan = {'scope': 'all', 'upper_id': upper, 'cutoff': timezone.now().isoformat()}
        count = CaptureHistory.objects.filter(id__lte=upper).count()
    elif scope == 'selected':
        try:
            ids = sorted(set(int(n) for n in request.POST.getlist('ids')))
            if not ids or len(ids) > 500 or any(n <= 0 for n in ids):
                raise ValueError()
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Pilih foto yang valid'}, status=400)
        ids = list(CaptureHistory.objects.filter(id__in=ids).values_list('id', flat=True))
        plan = {'scope': 'selected', 'ids': ids}
        count = len(ids)
    else:
        return JsonResponse({'error': 'Pilihan hapus tidak valid'}, status=400)
    return JsonResponse({'token': signing.dumps(plan, salt='archive-delete'), 'count': count, 'scope': scope})


@require_POST
def archive_delete_confirm(request):
    if request.POST.get('confirmation') != 'DELETE':
        return JsonResponse({'error': 'Konfirmasi penghapusan diperlukan'}, status=400)
    try:
        plan = signing.loads(request.POST.get('token', ''), salt='archive-delete', max_age=600)
    except signing.BadSignature:
        return JsonResponse({'error': 'Konfirmasi kedaluwarsa atau tidak valid'}, status=400)
    ids = plan['ids'] if plan['scope'] == 'selected' else list(
        CaptureHistory.objects.filter(id__lte=plan['upper_id']).values_list('id', flat=True)
    )
    try:
        result = run_job(publish_job(ids, pending_cutoff=plan.get('cutoff'), reason='manual_' + plan['scope']))
        return JsonResponse({'status': 'ok', **result})
    except Exception:
        LOG.exception('Archive deletion queued for retry')
        return JsonResponse({'error': 'Penghapusan belum selesai; layanan arsip akan mencoba ulang'}, status=503)


def process_arguments(cmdline):
    args = [os.fsdecode(value) for value in cmdline.split(b'\0') if value]
    # Chromium on this image rewrites argv into a single space-separated process title.
    return shlex.split(args[0]) if len(args) == 1 else args


def kiosk_pid():
    path = Path('/home/tebupi/.cache/tebupi-kiosk.pid')
    try:
        pid = int(path.read_text().strip())
        proc = Path('/proc') / str(pid)
        args = process_arguments(proc.joinpath('cmdline').read_bytes())
        if proc.stat().st_uid != os.getuid() or '--kiosk' not in args:
            return None
        if '--user-data-dir=/home/tebupi/.cache/tebupi-kiosk' not in args:
            return None
        if Path(args[0]).name != 'chromium':
            return None
        return pid
    except (OSError, ValueError):
        return None


def close_kiosk():
    pid = kiosk_pid()
    if pid is not None:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


@require_POST
def exit_kiosk(request):
    if not local_control(request):
        return JsonResponse({'error': 'Exit Kiosk tersedia pada layar Raspberry Pi'}, status=403)
    if kiosk_pid() is None:
        return JsonResponse({'error': 'Jendela kiosk tidak ditemukan'}, status=409)
    timer = threading.Timer(0.7, close_kiosk)
    timer.daemon = True
    timer.start()
    return JsonResponse({'status': 'ok'})


@require_POST
def shutdown_system(request):
    if not local_control(request):
        return JsonResponse({'error': 'Kontrol daya tersedia pada layar Raspberry Pi'}, status=403)
    try:
        subprocess.run(['systemctl', '--no-ask-password', 'poweroff'], capture_output=True, timeout=5, check=True)
    except (subprocess.SubprocessError, OSError):
        return JsonResponse({'error': 'Izin mematikan sistem belum tersedia; gunakan menu Shutdown desktop'}, status=403)
    return JsonResponse({'status': 'ok'})


@never_cache
@require_GET
def scan_wifi(request):
    if not local_control(request):
        return JsonResponse({'error': 'Pengaturan Wi-Fi tersedia pada layar Raspberry Pi'}, status=403)
    try:
        result = subprocess.run(['nmcli', '-t', '--escape', 'no', '-f', 'SSID,SIGNAL,SECURITY',
                                 'dev', 'wifi', 'list', '--rescan', 'yes'],
                                capture_output=True, text=True, check=True, timeout=15)
        networks, seen = [], set()
        for line in result.stdout.splitlines():
            parts = line.rsplit(':', 2)
            if len(parts) == 3 and parts[0] and parts[0] not in seen:
                seen.add(parts[0])
                networks.append(dict(zip(['ssid', 'signal', 'security'], parts)))
        return JsonResponse({'networks': networks, 'network': get_network_status()})
    except (subprocess.SubprocessError, OSError):
        return JsonResponse({'error': 'Gagal memindai Wi-Fi'}, status=503)


def _connect_saved_personal_wifi(ssid, password, env):
    """Update a saved WPA profile without replacing its security settings."""
    options = {'capture_output': True, 'text': True, 'check': True, 'env': env}
    profiles = subprocess.run(['nmcli', '-t', '-f', 'UUID,TYPE', 'connection', 'show'],
                              timeout=5, **options)
    matching = []
    for row in profiles.stdout.splitlines():
        profile_id, _, profile_type = row.partition(':')
        if profile_type != '802-11-wireless':
            continue
        detail = subprocess.run(
            ['nmcli', '--escape', 'no', '-g',
             '802-11-wireless.ssid,802-11-wireless.mode,802-11-wireless-security.key-mgmt',
             'connection', 'show', 'uuid', profile_id], timeout=5, **options)
        fields = detail.stdout.splitlines()
        if len(fields) == 3 and fields[0] == ssid and fields[1] in ('', 'infrastructure'):
            if fields[2] in ('wpa-psk', 'sae'):
                matching.append((profile_id, fields[2]))
    if len(matching) != 1:
        return False

    profile_id, key_mgmt = matching[0]
    subprocess.run(['nmcli', '--wait', '8', 'connection', 'modify', 'uuid', profile_id,
                    'wifi-sec.key-mgmt', key_mgmt, 'wifi-sec.psk', password], timeout=12, **options)
    subprocess.run(['nmcli', '--wait', '55', 'connection', 'up', 'uuid', profile_id],
                   timeout=60, **options)
    return True


def _connect_wifi_device(cmd, env):
    options = {'capture_output': True, 'text': True, 'check': True, 'env': env}
    try:
        subprocess.run(cmd, timeout=60, **options)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 10 or 'no network with ssid' not in (exc.stderr or '').lower():
            raise
        # Refresh stale access points before retrying a missing SSID.
        subprocess.run(['nmcli', '--wait', '10', 'dev', 'wifi', 'list', '--rescan', 'yes'],
                       timeout=13, **options)
        subprocess.run(cmd, timeout=60, **options)


@require_POST
def connect_wifi(request):
    if not local_control(request):
        return JsonResponse({'error': 'Pengaturan Wi-Fi tersedia pada layar Raspberry Pi'}, status=403)
    ssid = request.POST.get('ssid', '')
    password = request.POST.get('password', '')
    if not ssid or len(ssid.encode()) > 32 or '\x00' in ssid:
        return JsonResponse({'error': 'Nama Wi-Fi tidak valid'}, status=400)
    if '\x00' in password:
        return JsonResponse({'error': 'Kata sandi Wi-Fi tidak valid'}, status=400)
    cmd = ['nmcli', '--wait', '55', 'dev', 'wifi', 'connect', ssid]
    if password:
        cmd += ['password', password]
    env = {**os.environ, 'LC_ALL': 'C'}
    try:
        try:
            _connect_wifi_device(cmd, env)
        except subprocess.CalledProcessError as exc:
            # Some nmcli versions replace the security block on a saved profile
            # when a password is supplied, then fail because key-mgmt was lost.
            profile_error = '802-11-wireless-security.key-mgmt: property is missing'
            if not password or profile_error not in (exc.stderr or '').lower():
                raise
            if not _connect_saved_personal_wifi(ssid, password, env):
                return JsonResponse({'error': 'Profil Wi-Fi tersimpan tidak dapat dipilih. '
                                              'Periksa jaringan ini di pengaturan Wi-Fi Raspberry Pi.'}, status=409)
        return JsonResponse({'status': 'ok', 'network': get_network_status()})
    except subprocess.CalledProcessError as exc:
        error = (exc.stderr or '').lower()
        if exc.returncode == 10 and 'no network with ssid' in error:
            return JsonResponse({'error': 'Wi-Fi tidak ditemukan. Pastikan jaringan masih menyala, lalu pindai ulang.'}, status=404)
        if exc.returncode == 3:
            return JsonResponse({'error': 'Wi-Fi belum tersambung dalam batas waktu. Periksa sinyal dan coba lagi.'}, status=504)
        if 'not authorized' in error or 'permission denied' in error:
            return JsonResponse({'error': 'Raspberry Pi tidak memiliki izin untuk mengganti Wi-Fi.'}, status=403)
        if 'secrets were required' in error or 'invalid password' in error:
            return JsonResponse({'error': 'Wi-Fi memerlukan kata sandi yang benar. Periksa dan coba lagi.'}, status=400)
        LOG.warning('NetworkManager Wi-Fi command failed (exit %d)', exc.returncode)
        return JsonResponse({'error': 'Wi-Fi gagal tersambung. Periksa sinyal dan pengaturan jaringan.'}, status=400)
    except subprocess.TimeoutExpired:
        return JsonResponse({'error': 'Wi-Fi belum tersambung dalam batas waktu. Periksa sinyal dan coba lagi.'}, status=504)
    except OSError:
        return JsonResponse({'error': 'Pengaturan Wi-Fi tidak dapat diakses di Raspberry Pi.'}, status=503)


@require_GET
def media_file(request, path):
    root = Path(settings.MEDIA_ROOT).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.suffix.lower() not in {'.jpg', '.jpeg', '.png'}:
        raise Http404
    return FileResponse(target.open('rb'), content_type='image/jpeg' if target.suffix.lower() != '.png' else 'image/png')
