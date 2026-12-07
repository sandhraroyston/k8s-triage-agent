"""Clean every tool's output before the model sees it.

redact(): hide anything that looks like a secret. Logs, env vars and URLs often
carry passwords or tokens, and anything the model sees also ends up in Langfuse.
clip():   cap the size. Long output costs tokens, slows the model and can push
the important part out of its attention.
"""
import re

from .config import MAX_TOOL_OUTPUT

_SECRET_WORDS = r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)"
_SECRET_NAME = re.compile(rf"(?i){_SECRET_WORDS}")

_PATTERNS = [
    # KEY=value or key: value where the key looks secret, e.g. DB_PASSWORD=hunter2
    (re.compile(rf"(?i)\b([A-Z0-9_]*{_SECRET_WORDS}[A-Z0-9_]*)\b(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|\S+)"),
     r"\1\2<redacted>"),
    # Authorization: Bearer xxx / Basic xxx
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)(bearer|basic)\s+\S+"), r"\1\2 <redacted>"),
    # credentials inside URLs: scheme://user:pass@host
    (re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+@"), r"\1<redacted>@"),
    # JSON Web Tokens
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "<redacted-jwt>"),
]


def looks_secret(name: str) -> bool:
    """True for names like DB_PASSWORD or STRIPE_API_KEY."""
    return bool(_SECRET_NAME.search(name or ""))


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def clip(text: str, limit: int = MAX_TOOL_OUTPUT, keep: str = "head") -> str:
    """Cap text at `limit` characters.

    keep="head" keeps the start (most output); keep="tail" keeps the end, which is
    what you want for logs: the crash message is usually in the last lines.
    """
    if len(text) <= limit:
        return text
    dropped = len(text) - limit
    if keep == "tail":
        return f"...[truncated {dropped} chars]\n" + text[-limit:]
    return text[:limit] + f"\n...[truncated {dropped} chars]"


def safe(text: str, keep: str = "head") -> str:
    """Redact first, then clip."""
    return clip(redact(text), keep=keep)