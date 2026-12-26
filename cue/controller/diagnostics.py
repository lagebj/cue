"""Diagnostic hygiene: every text the protocol publishes passes through `safe_text`.

Controller-supplied content, exception messages, absolute paths, serial numbers and credentials are never
echoed. Details are short, bounded and mostly fixed sentences; where a configuration validator's wording
must be shown it is sanitised first.
"""
import re

DETAIL_LIMIT = 160
_CONTROL = re.compile(r'[\x00-\x1f\x7f-\x9f  ]')
_PATH = re.compile(r'(?<![\w<])(?:~|[A-Za-z]:)?(?:/[^\s\'",;:)\]}]+)+/?|(?<![\w<])[A-Za-z]:\\[^\s\'",;)]*')
_SECRET = re.compile(r'(?i)\b(serial|password|passwd|secret|token|credential|key|uniq)s?\b(\s*[=:]\s*)\S+')


def safe_text(text, limit: int = DETAIL_LIMIT) -> str:
    """Bounded single-line text without control characters, absolute paths or secret-looking assignments."""
    if not isinstance(text, str):
        return ''
    s = _CONTROL.sub(' ', text)
    s = _SECRET.sub(lambda m: f'{m.group(1)}{m.group(2)}<redacted>', s)
    s = _PATH.sub('<path>', s)
    s = ' '.join(s.split())
    return s if len(s) <= limit else s[:limit - 1] + '…'
