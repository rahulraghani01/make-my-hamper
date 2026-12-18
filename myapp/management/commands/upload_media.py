"""Copies the images in the local media/ folder to Cloudinary (one-time move to the live site).

    python manage.py upload_media            # needs CLOUDINARY_URL in .env

Only files the database actually uses are uploaded. Names stay the same, so nothing in the
database changes.
"""
import os

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import FileField


class Command(BaseCommand):
    help = "Upload the images referenced in the database from media/ to Cloudinary."

    def handle(self, *args, **options):
        if not os.environ.get("CLOUDINARY_URL"):
            raise CommandError("Add CLOUDINARY_URL to .env first (Cloudinary dashboard -> API environment variable).")
        from myapp.storage import CloudinaryStorage
        storage = CloudinaryStorage()
        names = set()
        for model in apps.get_models():
            fields = [f.name for f in model._meta.get_fields() if isinstance(f, FileField)]
            for field in fields:
                names.update(n for n in model.objects.exclude(**{field: ""}).values_list(field, flat=True) if n)
        done = missing = 0
        for name in sorted(names):
            path = os.path.join(settings.MEDIA_ROOT, name)
            if not os.path.exists(path):
                missing += 1
                self.stdout.write(self.style.WARNING(f"missing locally: {name}"))
                continue
            storage.upload_file(name, path)
            done += 1
            if done % 10 == 0:
                self.stdout.write(f"  {done} uploaded...")
        self.stdout.write(self.style.SUCCESS(f"Uploaded {done} images to Cloudinary ({missing} missing locally)."))
