"""Uploaded images on Cloudinary (used on the live site, where the server has no permanent disk).

Turned on by setting CLOUDINARY_URL (cloudinary://<api_key>:<api_secret>@<cloud_name>, from the
Cloudinary dashboard). File names stay the same as on your computer ("products/abc.webp"), so the
database doesn't change; each file is stored as public id "<folder>/products/abc" with its format.
"""
import io
import posixpath
import urllib.request

import cloudinary
import cloudinary.api
import cloudinary.uploader
import cloudinary.utils
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible

FOLDER = "makemyhamper"


def _split(name):
    name = str(name).replace("\\", "/").lstrip("/")
    stem, ext = posixpath.splitext(name)
    return f"{FOLDER}/{stem}", ext.lstrip(".").lower() or None


@deconstructible
class CloudinaryStorage(Storage):
    def __init__(self):
        cloudinary.config(secure=True)  # reads CLOUDINARY_URL from the environment

    def _save(self, name, content):
        public_id, ext = _split(name)
        content.seek(0)
        cloudinary.uploader.upload(content.read(), public_id=public_id, resource_type="image",
                                   overwrite=True, unique_filename=False, use_filename=False,
                                   **({"format": ext} if ext else {}))
        return str(name).replace("\\", "/")

    def _open(self, name, mode="rb"):
        with urllib.request.urlopen(self.url(name), timeout=20) as response:
            return ContentFile(response.read(), name=name)

    def exists(self, name):
        public_id, _ = _split(name)
        try:
            cloudinary.api.resource(public_id, resource_type="image")
            return True
        except cloudinary.exceptions.NotFound:
            return False

    def delete(self, name):
        public_id, _ = _split(name)
        cloudinary.uploader.destroy(public_id, resource_type="image", invalidate=True)

    def size(self, name):
        public_id, _ = _split(name)
        return cloudinary.api.resource(public_id, resource_type="image").get("bytes", 0)

    def url(self, name):
        public_id, ext = _split(name)
        return cloudinary.utils.cloudinary_url(public_id, resource_type="image", secure=True,
                                               **({"format": ext} if ext else {}))[0]

    def upload_file(self, name, path):
        """Used by `manage.py upload_media` to copy existing images up once."""
        with open(path, "rb") as f:
            return self._save(name, io.BytesIO(f.read()))
