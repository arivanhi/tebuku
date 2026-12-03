"""Loopback HTTP client for the standalone TebuPi BLE service (:8766)."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = os.environ.get('TEBU_BLE_URL', 'http://127.0.0.1:8766')


class BleBackendError(Exception):
    def __init__(self, message: str, code: int = 503):
        super().__init__(message)
        self.code = code


def call(path: str, data: dict | None = None, timeout: float = 8.0) -> dict:
    request = Request(
        BASE + path,
        data=json.dumps(data).encode('utf-8') if data is not None else None,
        headers={'Content-Type': 'application/json'},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        try:
            message = json.load(exc).get('error', 'Layanan BLE gagal memproses permintaan')
        except (ValueError, OSError):
            message = 'Layanan BLE gagal memproses permintaan'
        raise BleBackendError(message, exc.code) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise BleBackendError('Layanan BLE belum siap atau tidak merespons') from exc
