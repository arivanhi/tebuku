"""Loopback API for the independently managed camera/model process."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE = 'http://127.0.0.1:8765'


class BackendError(Exception):
    def __init__(self, message, code=503):
        super().__init__(message)
        self.code = code


def call(path, data=None, timeout=10):
    request = Request(BASE + path, data=json.dumps(data).encode() if data is not None else None,
                      headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        try:
            message = json.load(exc).get('error', 'Layanan kamera/model gagal')
        except (ValueError, OSError):
            message = 'Layanan kamera/model gagal'
        raise BackendError(message, exc.code) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise BackendError('Layanan kamera/model belum siap atau tidak merespons') from exc


def stream(model):
    try:
        with urlopen(BASE + '/stream?model=' + str(int(model)), timeout=20) as response:
            while True:
                # read1 forwards each available chunk; read(64K) can delay low-FPS frames.
                chunk = response.read1(65536)
                if not chunk:
                    return
                yield chunk
    except (URLError, TimeoutError, OSError):
        return
