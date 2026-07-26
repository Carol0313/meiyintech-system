"""Direct storage URLs for customer upload assets."""

from django.core.files.storage import default_storage


def customer_preview_storage_path(user_id, name=None):
    import uuid
    stem = name or uuid.uuid4().hex
    if not str(stem).endswith('.png'):
        stem = f'{stem}.png'
    return f'order_files/{user_id}/previews/{stem}'


def customer_upload_asset_url(request, rel_path: str) -> str:
    if not rel_path:
        return ''
    return default_storage.url(rel_path)


def rewrite_preview_url(request, preview_url: str = '', preview_path: str = '') -> str:
    """Return direct storage URL when path is known."""
    if preview_path:
        return default_storage.url(preview_path)
    return preview_url or ''
