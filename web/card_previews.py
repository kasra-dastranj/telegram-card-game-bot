"""Small, versioned Mini App previews; source artwork is retained."""
import hashlib
import logging
import os
import tempfile
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

DEFAULT_WIDTH = 480
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}
CACHE_DIR = '.miniapp-previews'
logger = logging.getLogger(__name__)


def source_version(source):
    stat = Path(source).stat()
    # A same-name replacement must invalidate both the server and browser cache.
    identity = f'{stat.st_size}:{stat.st_mtime_ns}:{stat.st_ctime_ns}:{stat.st_ino}'
    return hashlib.sha256(identity.encode()).hexdigest()[:20]


@lru_cache(maxsize=32)
def _encode(source, version, width, transparent):
    with Image.open(source) as raw:
        if raw.width * raw.height > 16_000_000:
            raise ValueError('card_preview_pixel_limit')
        image = ImageOps.exif_transpose(raw).convert('RGBA' if transparent else 'RGB')
        image.thumbnail((width, width * 3), Image.Resampling.LANCZOS)
        output = BytesIO()
        image.save(output, format='WEBP', quality=82, method=5)
        return output.getvalue()


def preview_bytes(source, width=DEFAULT_WIDTH, *, transparent=False):
    source = Path(source)
    prefix = hashlib.sha256(source.name.encode('utf-8')).hexdigest()[:24]
    prefix += '-alpha-' if transparent else '-rgb-'
    # Only the standard client size is persisted; arbitrary requested sizes
    # use a bounded in-memory cache.
    for _ in range(2):
        version = source_version(source)
        cached = source.parent / CACHE_DIR / f'{prefix}{version}.webp'
        if width == DEFAULT_WIDTH:
            try:
                encoded = cached.read_bytes()
                if source_version(source) == version:
                    return encoded
                continue
            except OSError:
                pass
        encoded = _encode(str(source), version, width, transparent)
        if source_version(source) != version:
            continue
        if width != DEFAULT_WIDTH:
            return encoded
        temporary = None
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cached.parent, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(encoded)
            os.chmod(temporary, source.stat().st_mode & 0o666)
            os.replace(temporary, cached)
            if source_version(source) == version:
                for obsolete in cached.parent.glob(f'{prefix}*.webp'):
                    if obsolete != cached:
                        try:
                            obsolete.unlink()
                        except OSError:
                            pass
        except OSError:
            # A read-only cache must not prevent the original request working.
            logger.warning('Could not persist Mini App card preview')
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return encoded
    raise OSError('card image changed while generating preview')


def prepare_preview(source, *, transparent=False):
    """Best-effort preparation, including on an administrator's upload."""
    try:
        preview_bytes(source, transparent=transparent)
    except (OSError, ValueError, Image.DecompressionBombError):
        logger.warning('Could not prepare Mini App card preview')


def prepare_directory(directory, *, transparent=False):
    directory = Path(directory)
    if not directory.is_dir():
        return
    extensions = {'.png'} if transparent else IMAGE_EXTENSIONS
    for source in directory.iterdir():
        if source.is_file() and source.suffix.lower() in extensions:
            prepare_preview(source, transparent=transparent)
