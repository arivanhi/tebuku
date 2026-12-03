"""Validation, 1-vs-multi-sample aggregation, and CSV/JSON export for TebuPi field samples."""
import csv
from datetime import datetime, timezone
import json
import math

IGNORED_EMPTY = ('', None)


def _finite_float(value, field_name: str, low: float | None = None, high: float | None = None) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'Nilai {field_name} tidak valid') from exc
    if not math.isfinite(num):
        raise ValueError(f'Nilai {field_name} harus berupa angka terukur')
    if low is not None and num < low:
        raise ValueError(f'Nilai {field_name} tidak boleh kurang dari {low}')
    if high is not None and num > high:
        raise ValueError(f'Nilai {field_name} melebihi batas maksimum')
    return num


def _preserve_num(val):
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    f = float(val)
    return int(f) if f.is_integer() and isinstance(val, int) else round(f, 1)


def _optional_float(value, name, low, high):
    return None if value in IGNORED_EMPTY else _finite_float(value, name, low, high)


def _rounded(value, digits=1):
    return None if value is None else round(value, digits)


def _mean(samples, key, digits=1):
    values = [sample[key] for sample in samples if sample[key] is not None]
    return round(sum(values) / len(values), digits) if values else None


def _sample_source(item):
    return item.get('source') if item.get('source') in ('manual', 'ble') else 'unknown'


def _normalize_npk_samples(raw_list) -> dict | None:
    if raw_list is None:
        return None
    if not isinstance(raw_list, list):
        raise ValueError('Daftar sampel NPK harus berupa array')
    if len(raw_list) == 0:
        return None
    if len(raw_list) > 50:
        raise ValueError('Maksimum 50 titik sampel NPK per penyimpanan')

    samples = []
    for idx, item in enumerate(raw_list, start=1):
        if not isinstance(item, dict):
            raise ValueError(f'Titik NPK #{idx} tidak valid')
        n = _finite_float(item.get('n'), 'Nitrogen (N)', 0, 10000)
        p = _finite_float(item.get('p'), 'Fosfor (P)', 0, 10000)
        k = _finite_float(item.get('k'), 'Kalium (K)', 0, 10000)
        h = _optional_float(item.get('h', item.get('humidity')), 'Kelembapan tanah', 0, 100)
        t = _optional_float(item.get('t', item.get('temperature')), 'Suhu tanah', -40, 100)
        ec = _optional_float(item.get('ec'), 'EC tanah', 0, 50000)
        ph = _optional_float(item.get('ph'), 'pH tanah', 0, 14)
        seq = int(item.get('seq', idx))
        samples.append({
            'seq': seq,
            'n': int(n) if float(n).is_integer() else round(n, 1),
            'p': int(p) if float(p).is_integer() else round(p, 1),
            'k': int(k) if float(k).is_integer() else round(k, 1),
            'h': _rounded(h),
            't': _rounded(t),
            'ec': int(round(ec)) if ec is not None else None,
            'ph': _rounded(ph),
            'source': _sample_source(item),
            'at': str(item.get('at') or item.get('received_at') or ''),
        })

    count = len(samples)
    if count == 1:
        s0 = samples[0]
        return {
            'sample_count': 1,
            'is_averaged': False,
            'summary': {
                'n': s0['n'],
                'p': s0['p'],
                'k': s0['k'],
                'humidity': s0['h'],
                'temperature': s0['t'],
                'ec': s0['ec'],
                'ph': s0['ph'],
            },
            'samples': samples,
        }

    return {
        'sample_count': count,
        'is_averaged': True,
        'summary': {
            'n': round(sum(s['n'] for s in samples) / count, 1),
            'p': round(sum(s['p'] for s in samples) / count, 1),
            'k': round(sum(s['k'] for s in samples) / count, 1),
            'humidity': _mean(samples, 'h'),
            'temperature': _mean(samples, 't'),
            'ec': _mean(samples, 'ec'),
            'ph': _mean(samples, 'ph'),
        },
        'samples': samples,
    }


def _normalize_brix_samples(raw_list) -> dict | None:
    if raw_list is None:
        return None
    if not isinstance(raw_list, list):
        raise ValueError('Daftar sampel Brix harus berupa array')
    if len(raw_list) == 0:
        return None
    if len(raw_list) > 50:
        raise ValueError('Maksimum 50 bacaan Brix per penyimpanan')

    samples = []
    for idx, item in enumerate(raw_list, start=1):
        if not isinstance(item, dict):
            raise ValueError(f'Bacaan Brix #{idx} tidak valid')
        bx = _finite_float(item.get('brix'), 'Brix', 0, 100)
        conf = _optional_float(item.get('conf'), 'Confidence Brix', 0, 100)
        seq = int(item.get('seq', idx))
        entry = {
            'seq': seq,
            'brix': round(bx, 1),
            'conf': int(conf) if conf is not None else None,
            'source': _sample_source(item),
            'at': str(item.get('at') or item.get('received_at') or ''),
        }
        if item.get('edge_y') is not None:
            entry['edge_y'] = round(_finite_float(item['edge_y'], 'edge_y', 0, 400), 1)
        if item.get('lum') is not None:
            entry['lum'] = int(_finite_float(item['lum'], 'lum', 0, 255))
        samples.append(entry)

    count = len(samples)
    if count == 1:
        s0 = samples[0]
        return {
            'sample_count': 1,
            'is_averaged': False,
            'summary': {
                'brix': s0['brix'],
                'conf': s0['conf'],
            },
            'samples': samples,
        }

    return {
        'sample_count': count,
        'is_averaged': True,
        'summary': {
            'brix': round(sum(s['brix'] for s in samples) / count, 1),
            'conf': _mean(samples, 'conf', 0),
        },
        'samples': samples,
    }


def normalize_sample_payload(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError('Payload data sampel tidak valid')

    varietas = str(data.get('varietas', '') or '').strip()[:120]
    catatan = str(data.get('catatan', '') or '').strip()[:500]

    raw_lebar = data.get('lebar_tanah_m')
    if isinstance(raw_lebar, str):
        raw_lebar = raw_lebar.strip().replace(',', '.')
    if raw_lebar in IGNORED_EMPTY:
        lebar_tanah_m = None
    else:
        val = _finite_float(raw_lebar, 'Lebar tanah', 0.01, 100000.0)
        lebar_tanah_m = round(val, 2)

    npk = _normalize_npk_samples(data.get('npk_samples'))
    brix = _normalize_brix_samples(data.get('brix_samples'))

    return {
        'schema_version': 1,
        'saved_at': datetime.now(timezone.utc).isoformat(),
        'varietas': varietas,
        'lebar_tanah_m': lebar_tanah_m,
        'catatan': catatan,
        'npk': npk,
        'brix': brix,
    }


def serialize_capture_record(row) -> dict:
    labels = row.review_labels if isinstance(row.review_labels, dict) else {}
    npk = labels.get('npk') if isinstance(labels.get('npk'), dict) else None
    brix = labels.get('brix') if isinstance(labels.get('brix'), dict) else None
    npk_sum = (npk or {}).get('summary') or {}
    brix_sum = (brix or {}).get('summary') or {}
    inf = row.inference_result if isinstance(row.inference_result, dict) else {}
    age = inf.get('age') if isinstance(inf.get('age'), dict) else {}
    ts = row.captured_at or row.created_at
    return {
        'id': row.id,
        'source': row.source,
        'captured_at': ts.isoformat() if ts else '',
        'review_status': row.review_status,
        'detection_result': row.detection_result or '',
        'detected_boxes': inf.get('count', 0),
        'age_mature': age.get('mature') if age.get('accepted') else None,
        'varietas': labels.get('varietas') or '',
        'lebar_tanah_m': labels.get('lebar_tanah_m'),
        'catatan': labels.get('catatan') or '',
        'npk_sample_count': npk.get('sample_count', 0) if npk else 0,
        'npk_is_averaged': bool(npk.get('is_averaged')) if npk else False,
        'npk_n': npk_sum.get('n'),
        'npk_p': npk_sum.get('p'),
        'npk_k': npk_sum.get('k'),
        'soil_humidity_pct': npk_sum.get('humidity'),
        'soil_temperature_c': npk_sum.get('temperature'),
        'soil_ec_us_cm': npk_sum.get('ec'),
        'soil_ph': npk_sum.get('ph'),
        'brix_sample_count': brix.get('sample_count', 0) if brix else 0,
        'brix_is_averaged': bool(brix.get('is_averaged')) if brix else False,
        'brix_pct': brix_sum.get('brix'),
        'brix_conf_pct': brix_sum.get('conf'),
        'raw_image': row.raw_image.name if getattr(row, 'raw_image', None) else '',
        'annotated_image': row.image.name if getattr(row, 'image', None) else '',
        'npk_samples_json': json.dumps(npk.get('samples', []), ensure_ascii=False) if npk else '[]',
        'brix_samples_json': json.dumps(brix.get('samples', []), ensure_ascii=False) if brix else '[]',
    }


CSV_COLUMNS = [
    'id', 'captured_at', 'review_status', 'detection_result', 'detected_boxes', 'age_mature',
    'varietas', 'lebar_tanah_m', 'catatan',
    'npk_sample_count', 'npk_is_averaged', 'npk_n', 'npk_p', 'npk_k',
    'soil_humidity_pct', 'soil_temperature_c', 'soil_ec_us_cm', 'soil_ph',
    'brix_sample_count', 'brix_is_averaged', 'brix_pct', 'brix_conf_pct',
    'raw_image', 'annotated_image', 'npk_samples_json', 'brix_samples_json',
]


def write_samples_csv(rows, stream) -> None:
    writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS, extrasaction='ignore')
    writer.writeheader()
    for row in rows:
        writer.writerow(serialize_capture_record(row))
