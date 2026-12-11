"""Valori esterni nel JSON-LD non possono uscire dal blocco script HTML."""

import json
from html.parser import HTMLParser

from fda.site.build import SiteBuilder


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts.append(dict(attrs))
            self.depth += 1

    def handle_endtag(self, tag):
        if tag == "script":
            self.depth -= 1


def test_json_ld_escapes_html_delimiters_and_preserves_data():
    malicious = '</ScRiPt><script>alert("x")</script>&'
    ctx = {"home_name": malicious, "away_name": "Napoli", "match_id": 1,
           "utc_kickoff": "2026-12-06T12:00:00Z", "stadium": {"name": malicious}}
    encoded = SiteBuilder._json_ld_match(ctx, "Serie A", "https://example.invalid")
    decoded = json.loads(encoded)
    assert decoded["homeTeam"]["name"] == malicious
    assert decoded["location"]["name"] == malicious
    assert "<" not in encoded and ">" not in encoded and "&" not in encoded
    parser = Scripts()
    parser.feed(f'<script type="application/ld+json">{encoded}</script>')
    assert parser.scripts == [{"type": "application/ld+json"}]
    assert parser.depth == 0
