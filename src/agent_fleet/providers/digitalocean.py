"""DigitalOcean adapter. Uses only the standard library; reads DIGITALOCEAN_TOKEN from the environment."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .base import Instance, InstanceNotFound, Provider

API_BASE = "https://api.digitalocean.com/v2"


class DigitalOceanError(RuntimeError):
    """Raised for configuration problems and failed API calls."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _tags_to_strings(tags: dict[str, str]) -> list[str]:
    return [f"{k}:{v}" for k, v in tags.items()]


def _strings_to_tags(tags: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for t in tags:
        key, sep, value = t.partition(":")
        if sep:
            out[key] = value
    return out


class DigitalOceanProvider(Provider):
    name = "digitalocean"

    def __init__(self, token: str | None = None) -> None:
        self._token = token or os.environ.get("DIGITALOCEAN_TOKEN")
        if not self._token:
            raise DigitalOceanError("DIGITALOCEAN_TOKEN is not set")

    def _request(self, method: str, path: str, body: dict | None = None, query: dict | None = None):
        url = API_BASE + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
                "User-Agent": "agent-fleet",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:300]
            raise DigitalOceanError(f"{method} {path} failed: HTTP {exc.code}: {detail}", status=exc.code) from None

    @staticmethod
    def _to_instance(d: dict) -> Instance:
        public_ip = None
        for net in d.get("networks", {}).get("v4", []):
            if net.get("type") == "public":
                public_ip = net.get("ip_address")
                break
        return Instance(
            id=str(d["id"]),
            name=d["name"],
            public_ip=public_ip,
            status=d.get("status", "unknown"),
            tags=_strings_to_tags(d.get("tags") or []),
        )

    def create_instance(
        self,
        *,
        name: str,
        size: str,
        region: str,
        image: str,
        user_data: str,
        tags: dict[str, str],
        ssh_key_ids: list[str],
    ) -> Instance:
        body = {
            "name": name,
            "region": region,
            "size": size,
            "image": image,
            "user_data": user_data,
            "tags": _tags_to_strings(tags),
            "monitoring": True,
            "ipv6": False,
            "backups": False,
        }
        if ssh_key_ids:
            body["ssh_keys"] = ssh_key_ids
        resp = self._request("POST", "/droplets", body=body)
        return self._to_instance(resp["droplet"])

    def destroy_instance(self, instance_id: str) -> None:
        try:
            self._request("DELETE", f"/droplets/{instance_id}")
        except DigitalOceanError as exc:
            if exc.status != 404:  # already gone is fine
                raise

    def list_instances(self, tag: str) -> list[Instance]:
        results: list[Instance] = []
        page = 1
        while True:
            resp = self._request(
                "GET", "/droplets", query={"tag_name": tag, "per_page": 200, "page": page}
            )
            results.extend(self._to_instance(d) for d in resp.get("droplets", []))
            if not (resp.get("links") or {}).get("pages", {}).get("next"):
                return results
            page += 1

    def get_instance(self, instance_id: str) -> Instance:
        try:
            resp = self._request("GET", f"/droplets/{instance_id}")
        except DigitalOceanError as exc:
            if exc.status == 404:
                raise InstanceNotFound(instance_id) from None
            raise
        return self._to_instance(resp["droplet"])
