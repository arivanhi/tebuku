from django.core.management.base import BaseCommand
from tebupi_web.deletion import expired_records,publish_job,run_job,retry_jobs,retention_cutoff

class Command(BaseCommand):
    help='Remove raw/annotated photos and rows older than one calendar month; dry run by default.'
    def add_arguments(self,parser):parser.add_argument('--commit',action='store_true')
    def handle(self,*args,**options):
        cutoff=retention_cutoff();ids=list(expired_records().values_list('id',flat=True))
        self.stdout.write(f'Cutoff {cutoff.isoformat()}; expired records: {len(ids)}')
        if options['commit']:
            retry_jobs()
            result=run_job(publish_job(ids,pending_cutoff=cutoff.isoformat(),reason='monthly_retention'))
            self.stdout.write(str(result))
