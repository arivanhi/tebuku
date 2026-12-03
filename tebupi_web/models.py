from django.db import models


class CaptureHistory(models.Model):
    image = models.ImageField(upload_to='captures/')
    raw_image = models.ImageField(upload_to='captures/raw/', blank=True)
    detection_result = models.CharField(max_length=255, blank=True, null=True)
    inference_result = models.JSONField(default=dict, blank=True)
    config_snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    event_id = models.UUIDField(null=True, blank=True, unique=True)
    source = models.CharField(max_length=8, choices=[('capture','Capture'),('live','Live')], default='capture', db_index=True)
    captured_at = models.DateTimeField(null=True, blank=True, db_index=True)
    review_status = models.CharField(max_length=12, choices=[('pending','Belum diverifikasi'),('verified','Terverifikasi'),('excluded','Dikecualikan')], default='pending')
    review_labels = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f'Capture at {self.created_at}'
