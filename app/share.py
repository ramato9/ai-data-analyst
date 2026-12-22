"""Posts a short message to a Teams, Slack or Discord channel through the channel's own webhook address."""
from __future__ import annotations

import os
from urllib.parse import urlparse

import httpx

from .workspace import DataError

MAX_TEXT = 6000  # Teams refuses messages over 28 KB
# Only these services, over https: a mistyped address must not send results somewhere else.
SERVICES = {
    "Teams": (".webhook.office.com", ".logic.azure.com", ".powerplatform.com", ".powerautomate.com"),
    "Slack": (".slack.com",),
    "Discord": (".discord.com", ".discordapp.com"),
}


def service_of(url: str) -> str | None:
    parts = urlparse(url)
    host = "." + (parts.hostname or "")
    if parts.scheme != "https":
        return None
    return next((name for name, ends in SERVICES.items() if host.endswith(ends)), None)


def channel_url(settings: dict) -> str:
    return settings.get("channel") or os.environ.get("CHANNEL_WEBHOOK_URL", "").strip()


def payload(service: str, title: str, text: str) -> dict:
    if service == "Teams":
        return {"type": "message", "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None,
            "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
                        "msteams": {"width": "Full"}, "body": [
                            {"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Large", "wrap": True},
                            *({"type": "TextBlock", "text": p, "wrap": True} for p in text.split("\n") if p.strip())]}}]}
    if service == "Slack":
        safe = f"*{title}*\n{text}".replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return {"text": safe}
    return {"content": f"**{title}**\n{text}"[:2000], "allowed_mentions": {"parse": []}}


async def post(url: str, title: str, text: str) -> str:
    service = service_of(url)
    if not service:
        raise DataError("Use the https webhook address of a Teams, Slack or Discord channel.")
    if not text.strip():
        raise DataError("Write a message first.")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r = await client.post(url, json=payload(service, title[:200], text[:MAX_TEXT]))
    except httpx.HTTPError as e:
        raise DataError(f"{service} could not be reached ({type(e).__name__}).") from None
    if r.status_code >= 300:
        raise DataError(f"{service} did not accept the message (error {r.status_code}). Check the webhook address.")
    return service
