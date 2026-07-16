"""Same-origin URLs for customer upload assets (avoids OSS CORS on canvas)."""

from urllib.parse import quote

from django.urls import reverse


def customer_preview_storage_path(user_id, name=None):
    import uuid
    stem = name or uuid.uuid4().hex
    if not str(stem).endswith('.png'):
        stem = f'{stem}.png'
    return f'order_files/{user_id}/previews/{stem}'


def customer_upload_asset_url(request, rel_path: str) -> str:
    if not rel_path:
        return ''
    return request.build_absolute_uri(
        reverse('api_customer_upload_asset') + '?path=' + quote(rel_path, safe=''),
    )


def rewrite_preview_url(request, preview_url: str = '', preview_path: str = '') -> str:
    """Prefer same-origin asset URL when storage path is known."""
    if preview_path:
        return customer_upload_asset_url(request, preview_path)
    return preview_url or ''
