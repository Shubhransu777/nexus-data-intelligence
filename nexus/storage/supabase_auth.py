"""Supabase Auth REST client (pure Python stdlib — zero extra deps, zero service_role)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class SupabaseAuthError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class SupabaseAuthClient:
    """Calls Supabase GoTrue /auth/v1/* endpoints using only the publishable key."""

    def __init__(self, supabase_url: str, publishable_key: str) -> None:
        self.base_url = supabase_url.rstrip("/")
        self.publishable_key = publishable_key

    def _request(
        self,
        path: str,
        method: str = "POST",
        payload: dict[str, Any] | None = None,
        access_token: str | None = None,
    ) -> dict[str, Any]:
        headers = {
            "apikey": self.publishable_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            msg = raw_err
            try:
                parsed = json.loads(raw_err)
                msg = parsed.get("msg") or parsed.get("error_description") or parsed.get("message") or parsed.get("error") or raw_err
            except json.JSONDecodeError:
                pass
            raise SupabaseAuthError(str(msg), status_code=exc.code) from exc

    def sign_up(self, email: str, password: str) -> dict[str, Any]:
        return self._request("/auth/v1/signup", method="POST", payload={"email": email, "password": password})

    def sign_in(self, email: str, password: str) -> dict[str, Any]:
        return self._request(
            "/auth/v1/token?grant_type=password",
            method="POST",
            payload={"email": email, "password": password},
        )

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._request(
            "/auth/v1/token?grant_type=refresh_token",
            method="POST",
            payload={"refresh_token": refresh_token},
        )

    def get_user(self, access_token: str) -> dict[str, Any]:
        return self._request("/auth/v1/user", method="GET", access_token=access_token)

    def sign_out(self, access_token: str) -> None:
        try:
            self._request("/auth/v1/logout", method="POST", access_token=access_token)
        except SupabaseAuthError:
            pass
