from django.apps import AppConfig
from django.contrib.admin import apps as admin_apps


class MyappConfig(AppConfig):
    default = True
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'myapp'
    verbose_name = 'Store'

    def ready(self):
        # every photo uploaded to the store is resized and saved as WebP (see myapp/images.py)
        from django.db.models import ImageField
        from django.db.models.signals import pre_save
        from .images import optimise_new_uploads
        for model in self.get_models():
            if any(isinstance(f, ImageField) for f in model._meta.fields):
                pre_save.connect(optimise_new_uploads, sender=model, dispatch_uid=f"optimise-images-{model.__name__}")


class StoreAdminConfig(admin_apps.AdminConfig):
    """Django admin, with the store's dashboard / analytics site as the default `admin.site`."""
    default = False
    default_site = 'myapp.admin_site.StoreAdminSite'
