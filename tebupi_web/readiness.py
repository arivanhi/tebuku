"""Read-only readiness checks for the database-backed web application."""
from django.contrib.sessions.models import Session
from django.db import DatabaseError, connection

from .models import CaptureHistory


def database_ready():
    try:
        # A successful TCP connection alone does not prove required tables exist.
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            cursor.fetchone()
        Session.objects.values_list('session_key', flat=True).first()
        CaptureHistory.objects.values('id', 'source', 'event_id').first()
        return True
    except DatabaseError:
        connection.close()
        return False
