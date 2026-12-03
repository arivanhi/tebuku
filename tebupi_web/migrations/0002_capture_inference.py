from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tebupi_web', '0001_initial')]
    operations = [
        migrations.AddField(model_name='capturehistory', name='raw_image',
                            field=models.ImageField(blank=True, upload_to='captures/raw/')),
        migrations.AddField(model_name='capturehistory', name='inference_result',
                            field=models.JSONField(blank=True, default=dict)),
    ]
