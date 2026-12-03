from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('tebupi_web','0002_capture_inference')]
    operations = [
        migrations.AddField(model_name='capturehistory', name='event_id', field=models.UUIDField(null=True,blank=True,unique=True)),
        migrations.AddField(model_name='capturehistory', name='source', field=models.CharField(max_length=8,choices=[('capture','Capture'),('live','Live')],default='capture',db_index=True)),
        migrations.AddField(model_name='capturehistory', name='captured_at', field=models.DateTimeField(null=True,blank=True,db_index=True)),
        migrations.AddField(model_name='capturehistory', name='review_status', field=models.CharField(max_length=12,choices=[('pending','Belum diverifikasi'),('verified','Terverifikasi'),('excluded','Dikecualikan')],default='pending')),
        migrations.AddField(model_name='capturehistory', name='review_labels', field=models.JSONField(default=dict,blank=True)),
    ]
