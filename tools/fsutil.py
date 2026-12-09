"""Small file helpers shared by the build steps."""
import os
from pathlib import Path


def write_atomic(path, data, if_changed=False):
    """Write text or bytes so a reader (the live web server) never sees a half-written file: write a temporary file
    next to it, then swap it in. With if_changed, leave the file (and its date) alone when the content is the same,
    so later steps can skip work for unchanged sheets. Returns True if the file was written."""
    path = Path(path)
    raw = data.encode('utf8') if isinstance(data, str) else data
    if if_changed and path.exists() and path.stat().st_size == len(raw) and path.read_bytes() == raw:
        return False
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    tmp.write_bytes(raw)
    os.replace(tmp, path)
    return True


def safe_url(u):
    """Only plain web links from data sources: anything else (javascript:, data:, ...) is dropped."""
    u = (u or '').strip()
    return u if u.lower().startswith(('https://', 'http://')) and not any(c in u for c in '"<>\n\r') else ''
