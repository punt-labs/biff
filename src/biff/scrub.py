"""Render URLs and validation errors without leaking credentials or bodies."""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import ValidationError

__all__ = ["Scrub"]


class Scrub:
    """Render URLs and validation errors without leaking credentials or bodies."""

    @staticmethod
    def relay_url(url: str) -> str:
        """Return ``host[:port]`` from the first server in *url*, dropping creds.

        A NATS URL may embed ``user:pass@`` and may be a comma-separated
        cluster list. Never log or embed userinfo in a message -- log lines,
        warnings, and exception text must use this instead of the raw
        (credential-bearing) URL. Input without a ``scheme://`` or that does
        not parse yields a placeholder rather than echoing the raw URL.
        """
        first = url.split(",", 1)[0].strip()
        if "://" not in first:
            # Without a scheme a mistyped secret is indistinguishable from a
            # host, so nothing of it is shown.
            return "<unknown host>"
        try:
            parts = urlsplit(first)
            host, port = parts.hostname, parts.port
        except ValueError:
            return "<unknown host>"
        if host is None:
            return "<unknown host>"
        if ":" in host:  # IPv6 — bracket regardless of port
            host = f"[{host}]"
        return f"{host}:{port}" if port is not None else host

    @staticmethod
    def validation_error(exc: ValidationError | ValueError) -> str:
        """Render a validation failure without leaking the frame content.

        ``ValidationError.__str__`` embeds ``input_value`` — the raw frame body,
        which for a talk/mail frame is private plaintext.  Return only the field
        locations and error types, with input, url, and context stripped, so a
        poison-frame log line cannot leak a message body.  A plain ``ValueError``
        (no structured errors) degrades to its type name — never its message.

        Safe only for models whose validation-error ``loc`` cannot contain
        input-derived keys: no ``extra='forbid'`` and no dict-keyed fields.  On such
        a model ``loc`` would carry attacker-controlled key names and this would
        leak input — reuse elsewhere must re-verify that invariant.
        """
        if not isinstance(exc, ValidationError):
            return type(exc).__name__
        return "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}:{err['type']}"
            for err in exc.errors(
                include_input=False, include_url=False, include_context=False
            )
        )
