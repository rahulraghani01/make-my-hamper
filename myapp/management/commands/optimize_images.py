"""Shrinks photos that are already uploaded (new uploads are optimised automatically).

    python manage.py optimize_images            # show what would change
    python manage.py optimize_images --apply    # write WebP copies and point the records at them

Originals are kept on disk next to the new files, so nothing is lost. Once you've checked the site,
you can delete the old files yourself.
"""
from django.apps import apps
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db.models import ImageField

from myapp.images import optimise


class Command(BaseCommand):
    help = "Resize and convert large uploaded images to WebP (originals are kept)."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Actually write the files and update the records.")

    def handle(self, *args, **opts):
        apply = opts["apply"]
        before = after = changed = 0
        done = {}  # same file used by several records -> convert once
        for model in apps.get_app_config("myapp").get_models():
            fields = [f for f in model._meta.fields if isinstance(f, ImageField)]
            for field in fields:
                for obj in model.objects.exclude(**{field.name: ""}).exclude(**{f"{field.name}__isnull": True}):
                    name = getattr(obj, field.attname).name
                    if not name or not default_storage.exists(name):
                        continue
                    if name in done:
                        new_name = done[name]
                    else:
                        with default_storage.open(name, "rb") as fh:
                            size = default_storage.size(name)
                            result = optimise(fh, name)
                        if result is None:
                            continue
                        target, data = result
                        before += size
                        after += len(data)
                        self.stdout.write(f"  {name}: {size // 1024} KB -> {len(data) // 1024} KB")
                        if not apply:
                            done[name] = name
                            continue
                        new_name = default_storage.save(target, ContentFile(data))
                        done[name] = new_name
                    if apply and new_name != name:
                        model.objects.filter(pk=obj.pk).update(**{field.name: new_name})
                        changed += 1
        saved = (before - after) // 1024
        if apply:
            self.stdout.write(self.style.SUCCESS(
                f"Optimised {len(done)} files, updated {changed} records, saved {saved} KB. Originals kept."))
        else:
            self.stdout.write(f"{len(done)} files would shrink by {saved} KB. Run with --apply to do it.")
