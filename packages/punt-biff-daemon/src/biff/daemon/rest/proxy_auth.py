"""One-use tickets for the local proxy; the run-directory token stays on disk."""

from __future__ import annotations

from secrets import token_urlsafe
from time import monotonic
from typing import TYPE_CHECKING, Self, final

from pydantic import ValidationError
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from biff.daemon.rest.api import body
from biff.wire.frame_proof import Challenge, Handshake, Proof

if TYPE_CHECKING:
    from starlette.requests import Request

_LIFETIME = 5.0
_LIMIT = 512


@final
class ProxyAuth:
    """Use the same two proofs as a session without needing a session ID."""

    __slots__ = ("_pending", "_tickets", "_token")
    _pending: dict[str, tuple[float, str]]
    _tickets: dict[str, float]
    _token: str

    def __new__(cls, token: str) -> Self:
        """Scope proofs and short-lived tickets to this listener."""
        self = super().__new__(cls)
        self._token = token
        self._pending = {}
        self._tickets = {}
        return self

    def routes(self) -> list[Route]:
        """Expose the two halves of the proxy handshake."""
        return [
            Route("/auth/challenge", self.challenge, methods=["POST"]),
            Route("/auth/bind", self.bind, methods=["POST"]),
        ]

    async def challenge(self, request: Request) -> Response:
        """Prove the daemon's identity before the proxy sends any payload."""
        try:
            challenge = Challenge.model_validate_json(await body(request))
        except (ValidationError, BufferError, TimeoutError):
            return Response(status_code=400)
        now = monotonic()
        self._pending = {k: v for k, v in self._pending.items() if v[0] > now}
        if len(self._pending) >= _LIMIT:
            return Response(status_code=429)
        nonce = Handshake.fresh_nonce()
        client = challenge.client_nonce
        self._pending[nonce] = now + _LIFETIME, client
        # Bind the proof to the listening socket, never the caller's Host header.
        port = request.scope["server"][1]
        mac = Handshake.daemon_mac(self._token, f"127.0.0.1:{port}:{client}", nonce)
        return JSONResponse({"daemon_nonce": nonce, "mac": mac})

    async def bind(self, request: Request) -> Response:
        """Consume a challenge even on a failed attempt."""
        try:
            proof = Proof.model_validate_json(await body(request))
        except (ValidationError, BufferError, TimeoutError):
            return Response(status_code=400)
        now = monotonic()
        pair = self._pending.pop(proof.daemon_nonce, None)
        if pair is None or pair[0] <= now:
            return Response(status_code=401)
        expected = Handshake.client_mac(self._token, proof.daemon_nonce, pair[1])
        if not Handshake.matches(proof.mac, expected):
            return Response(status_code=401)
        self._tickets = {k: v for k, v in self._tickets.items() if v > now}
        if len(self._tickets) >= _LIMIT:
            return Response(status_code=429)
        ticket = token_urlsafe(32)
        self._tickets[ticket] = now + _LIFETIME
        return JSONResponse({"binding": ticket}, headers={"Cache-Control": "no-store"})

    def redeem(self, headers: list[str]) -> bool:
        """Accept each ticket for exactly one hook or MCP connection."""
        if len(headers) != 1 or not headers[0].startswith("Bearer "):
            return False
        return self._tickets.pop(headers[0][7:], 0.0) > monotonic()
