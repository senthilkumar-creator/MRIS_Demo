"""Finding policy pages the home page does not link directly: same-site hosts, a second link round, common paths."""
import asyncio

import httpx

from mris.scraper.fetcher import fetch_site
from mris.scraper.parser import find_page_links, heading_names, on_site, site_roots
from mris.scraper.policy import CrawlPolicy

BODY = '<p>We sell notebooks, stationery and school supplies in Canada.</p>' * 20


def page(title, links=""):
    return f"<html><head><title>{title}</title></head><body><h1>{title}</h1>{links}{BODY}</body></html>"


def crawl(pages, url="https://example.com", status=None):
    """fetch_site against a mock site; pages: {(host, path): html}. Returns (SiteData, requested URLs)."""
    asked = []

    def handler(req):
        asked.append(str(req.url))
        html = pages.get((req.url.host, req.url.path))
        if html is None:
            return httpx.Response(404, text="Not found")
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_site(client, 0, url, CrawlPolicy())
    return asyncio.run(run()), asked


def test_same_site_hosts():
    roots = site_roots("example.com", "https://www.example.com/")
    assert roots == {"example.com"}
    assert on_site("https://www.example.com/terms", roots)
    assert on_site("https://example.com/terms", roots)
    assert on_site("https://help.example.com/returns", roots)
    assert not on_site("https://other.test/terms", roots)
    assert not on_site("https://notexample.com/terms", roots)        # a suffix of the name is not enough
    assert not on_site("https://example.com.evil.test/terms", roots)


def test_links_to_www_and_help_subdomain_are_found():
    html = ('<a href="https://www.example.com/terms">Terms of service</a>'
            '<a href="https://help.example.com/returns">Return policy</a>'
            '<a href="https://other.test/contact">Contact us</a>')
    links = find_page_links(html, "https://example.com/")
    assert links["terms"] == ["https://www.example.com/terms"]
    assert links["refund"] == ["https://help.example.com/returns"]
    assert "contact" not in links


def test_heading_must_name_the_page_type():
    assert heading_names(page("Terms of Service"), "terms")
    assert heading_names(page("Contact Us"), "contact")
    assert heading_names(page("Returns & Exchanges"), "refund")
    assert not heading_names(page("My Store"), "terms")


def test_policy_page_linked_from_help_page_is_fetched(monkeypatch):
    monkeypatch.setenv("MRIS_ALLOW_PRIVATE_NETWORKS", "1")
    monkeypatch.setenv("MRIS_RESPECT_ROBOTS", "0")
    pages = {
        ("example.com", "/"): page("My Store", '<a href="https://help.example.com/">Contact us</a>'),
        ("help.example.com", "/"): page("Help centre", '<a href="/returns">Return policy</a>'),
        ("help.example.com", "/returns"): page("Returns", "Returns accepted within 30 days."),
    }
    site, _ = crawl(pages)
    kinds = {p.page_type: p.url for p in site.pages}
    assert kinds["contact"] == "https://help.example.com/"
    assert kinds["refund"] == "https://help.example.com/returns"


def test_common_paths_are_tried_and_checked(monkeypatch):
    monkeypatch.setenv("MRIS_ALLOW_PRIVATE_NETWORKS", "1")
    monkeypatch.setenv("MRIS_RESPECT_ROBOTS", "0")
    home = page("My Store")                       # an app shell that links nothing
    pages = {
        ("example.com", "/"): home,
        ("example.com", "/terms"): page("Terms of Service"),
        ("example.com", "/returns"): home,         # answers with the home page: not a returns page
    }
    site, asked = crawl(pages)
    kinds = [p.page_type for p in site.pages]
    assert kinds.count("terms") == 1
    assert "refund" not in kinds
    guessed = [u for u in asked if u.rstrip("/") != "https://example.com"]
    assert len(guessed) == 4                       # guess_policy_paths: one try for each missing page type


def test_page_on_another_site_after_redirect_is_dropped(monkeypatch):
    monkeypatch.setenv("MRIS_ALLOW_PRIVATE_NETWORKS", "1")
    monkeypatch.setenv("MRIS_RESPECT_ROBOTS", "0")

    def handler(req):
        if req.url.host == "example.com" and req.url.path == "/":
            return httpx.Response(200, text=page("My Store", '<a href="/terms">Terms of service</a>'))
        if req.url.path == "/terms" and req.url.host == "example.com":
            return httpx.Response(302, headers={"location": "https://other.test/terms"})
        return httpx.Response(200, text=page("Terms of Service"))

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await fetch_site(client, 0, "https://example.com", CrawlPolicy())
    site = asyncio.run(run())
    assert all("other.test" not in p.url for p in site.pages)
