"""Local administrator settings shared by discovery and refresh detection."""

import json
from pathlib import Path

from pi_platform.core.runtime.runtime_checkpoint import atomic_json

DEFAULT_SOURCE_MASKS = ('*.log', '*.LOG', '*.log.*', '*.LOG.*', 'hs_err_pid*')
_MAX_BYTES = 65536


def _path(cache_root):
    path = Path(cache_root) / 'config' / 'source-exclusions.json'
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError('Linked source exclusion settings are unavailable')
    return path


def _validate(patterns):
    if not isinstance(patterns, list) or len(patterns) > 128:
        raise ValueError('Provide a list of up to 128 source exclusion masks')
    for mask in patterns:
        if (not isinstance(mask, str) or not mask or mask != mask.strip()
                or len(mask) > 256 or mask.startswith(('/', '!'))
                or '\\' in mask or ':' in mask or '..' in mask.split('/')
                or any(ord(char) < 32 or ord(char) == 127 for char in mask)):
            raise ValueError('Use nonempty relative source masks with forward slashes')
    return tuple(dict.fromkeys(patterns))


def load_source_masks(cache_root):
    try:
        with _path(cache_root).open('rb') as stream:
            raw = stream.read(_MAX_BYTES + 1)
    except FileNotFoundError:
        return DEFAULT_SOURCE_MASKS
    if len(raw) > _MAX_BYTES:
        raise ValueError('Source exclusion settings are too large')
    return _validate(json.loads(raw))


def save_source_masks(cache_root, patterns):
    masks = _validate(patterns)
    if len(json.dumps(masks).encode()) > _MAX_BYTES:
        raise ValueError('Source exclusion settings are too large')
    atomic_json(_path(cache_root), masks)
    return masks
