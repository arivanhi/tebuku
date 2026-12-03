import time

from django.core.management.base import BaseCommand, CommandError

from tebupi_web.readiness import database_ready


class Command(BaseCommand):
    help = 'Wait for the database and required application tables before serving requests.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--timeout', type=float, default=90)

    def handle(self, *args, **options):
        if options['timeout'] <= 0:
            raise CommandError('Timeout must be positive')
        deadline = time.monotonic() + options['timeout']
        self.stdout.write('Waiting for application database...')
        while not database_ready():
            if time.monotonic() >= deadline:
                raise CommandError('Database is not ready; web startup will be retried')
            time.sleep(1)
        self.stdout.write('Application database is ready')
