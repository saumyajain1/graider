import socket

from django.conf import settings


def notify_worker():
    if not settings.GRAIDER_AI_JOBS_ENABLED:
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(settings.GRAIDER_AI_WAKE_SOCKET)
            client.sendall(b"wake")
            return client.recv(16) == b"ready"
    except OSError:
        return False
