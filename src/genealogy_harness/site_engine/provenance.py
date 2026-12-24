"""Resolve the source artifact behind a selected reading image."""

from pathlib import Path


SOURCE_SUFFIXES = {'.pdf', '.jpg', '.jpeg', '.png', '.tif', '.tiff',
                   '.jp2', '.webp', '.gif', '.heic'}


def resolve_original(root, page, source, *, require_file=True):
    """Allow real image/PDF parents, including a parent distinct from the preview.

    A source register may cite a research report. Such an entry needs an explicit
    artifact parent; hashing that report would not preserve image provenance.
    Metadata-only checks validate the reference without requiring private files.
    """
    relative = page.get('original_path', source.get('path'))
    if not isinstance(relative, str) or not relative:
        raise ValueError('Missing original_path for selected reading image')
    original = Path(root) / relative
    if original.suffix.lower() not in SOURCE_SUFFIXES:
        raise ValueError(f'Original must be a source image or PDF, not a report/text file: {relative}; set original_path explicitly')
    if require_file and not original.is_file():
        raise ValueError(f'Missing original: {original}')
    return relative
