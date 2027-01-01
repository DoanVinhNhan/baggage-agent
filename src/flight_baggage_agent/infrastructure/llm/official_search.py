"""Optional search over public official sites. Never fetch model-provided URLs."""

from html import unescape
from urllib.parse import urlsplit

import httpx

from flight_baggage_agent.application.ports.agent import WebHit

DOMAINS = (
    "vietnamairlines.com",
    "vietjetair.com",
    "caa.gov.vn",
    "caav.gov.vn",
    "bocongan.gov.vn",
    "vanban.chinhphu.vn",
    "vbpl.vn",
    "iata.org",
    "icao.int",
)


class OfficialSearch:
    def __init__(self, key: str):
        self._key = key

    def search(self, query: str) -> list[WebHit]:
        sites = " OR ".join("site:" + s for s in DOMAINS)
        try:
            reply = httpx.get(
                "https://api.search.brave.com/res/v1/web/search",
                headers={"X-Subscription-Token": self._key},
                params={"q": f"{query} ({sites})", "count": 10, "text_decorations": "false"},
                follow_redirects=False,
                timeout=12.0,
            )
            reply.raise_for_status()
            hits = []
            for row in reply.json().get("web", {}).get("results", []):
                link = urlsplit(row["url"])
                host = link.hostname or ""
                if (
                    link.scheme == "https"
                    and link.username is None
                    and link.port in (None, 443)
                    and any(host == domain or host.endswith("." + domain) for domain in DOMAINS)
                    and row.get("description")
                ):
                    hits.append(
                        WebHit(row["title"][:200], row["url"], unescape(row["description"])[:1200])
                    )
            return hits[:3]
        except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
            raise ValueError("Tra cứu web tạm thời không khả dụng.") from None
