"""Export raw images and provenance. Predictions never become gold labels automatically."""
import hashlib
import json
from pathlib import Path
import zipfile
import tempfile
import shutil
from django.core.management.base import BaseCommand,CommandError
from tebupi_web.models import CaptureHistory

class Command(BaseCommand):
    help='Export collected raw photos + prediction metadata for later human annotation.'
    def add_arguments(self,parser):
        parser.add_argument('--output',required=True)
        parser.add_argument('--source',choices=['all','live','capture'],default='all')
        parser.add_argument('--after-id',type=int,default=0)
        parser.add_argument('--through-id',type=int)
    def handle(self,*args,**options):
        out=Path(options['output']).expanduser()
        if out.exists(): raise CommandError('Output already exists; choose a new filename')
        items=CaptureHistory.objects.filter(id__gt=options['after_id']).exclude(raw_image='').order_by('id')
        if options['source']!='all': items=items.filter(source=options['source'])
        upper=options['through_id'] or (items.last().id if items.exists() else 0)
        items=items.filter(id__lte=upper)
        count=0;out.parent.mkdir(parents=True,exist_ok=True)
        try:
            with tempfile.TemporaryFile(mode='w+b',dir=out.parent) as manifest, zipfile.ZipFile(out,'x',compression=zipfile.ZIP_STORED) as archive:
                archive.writestr('README.txt','Raw images only. Metadata model_prediction is NOT ground truth. Annotate/review images; split by field/session/time to prevent train/test leakage.\n')
                for item in items.iterator(chunk_size=100):
                        path=Path(item.raw_image.path)
                        if not path.is_file(): raise CommandError(f'Missing raw image for record {item.pk}')
                        image_name=f'images/{item.pk:08d}_{item.event_id.hex if item.event_id else "legacy"}.jpg'
                        archive.write(path,image_name)
                        row={'id':item.pk,'event_id':str(item.event_id) if item.event_id else None,'image':image_name,
                             'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'source':item.source,
                             'captured_at':item.captured_at.isoformat() if item.captured_at else None,
                             'created_at':item.created_at.isoformat(),'config':item.config_snapshot,
                             'model_prediction':item.inference_result,'review_status':item.review_status,
                             'review_labels':item.review_labels,'automatically_verified':False}
                        manifest.write((json.dumps(row,ensure_ascii=False)+'\n').encode());count+=1
                manifest.seek(0)
                with archive.open('manifest.jsonl','w') as destination:
                    shutil.copyfileobj(manifest,destination)
        except Exception:
            out.unlink(missing_ok=True);raise
        self.stdout.write(f'Exported {count} raw photos through id {upper}: {out}')
