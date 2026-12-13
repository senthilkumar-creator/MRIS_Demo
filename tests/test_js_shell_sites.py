"""Sites built with JavaScript: large HTML with no readable text (goapotik.com, letgo.com, torpedo7.co.nz)."""
import asyncio
from unittest.mock import AsyncMock, patch

import httpx

from mris.processing.clean import clean_site
from mris.schema import FetchStatus, Page, SiteData
from mris.scraper.fetcher import fetch_site
from mris.scraper.parser import page_description

HEAD = ('<head><title>Torpedo7 | Outdoor gear</title>'
        '<meta name="description" content="Shop camping, bikes and snow gear."></head>')
# Over 500 bytes, so the old size check called it a real page, but only scripts and a menu.
SHELL = ("<html>" + HEAD + "<body><nav>Sign in Wishlist Help</nav><div id=app></div>"
         + "<script>var x = 1;</script>" * 40 + "</body></html>")
RENDERED = "<html><body><h1>Torpedo7</h1>" + "<p>You can no longer purchase on this website.</p>" * 5 + "</body></html>"


def _run(html: str, dynamic: dict, monkeypatch):
    monkeypatch.setenv("MRIS_ENABLE_DYNAMIC_FALLBACK", "1")

    async def go():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html, request=request))
        async with httpx.AsyncClient(transport=transport) as client:
            with patch("mris.scraper.fetcher.fetch_dynamic_page", new_callable=AsyncMock) as mock:
                mock.return_value = dynamic
                return await fetch_site(client, 1, "https://example.com"), mock
    return asyncio.run(go())


def test_large_shell_is_rendered(monkeypatch):
    site, mock = _run(SHELL, {"status": "ok", "url": "https://example.com/", "html": RENDERED,
                              "status_code": 200, "error": None}, monkeypatch)
    mock.assert_awaited()
    assert site.status == FetchStatus.OK and "no longer purchase" in site.pages[0].html


def test_browser_refusal_is_blocked(monkeypatch):
    site, _ = _run(SHELL, {"status": "http_error", "url": "https://example.com/", "html": "Access Denied",
                           "status_code": 403, "error": "HTTP 403"}, monkeypatch)
    assert site.status == FetchStatus.BLOCKED and "403" in site.error


def test_site_with_no_readable_text_is_limited(monkeypatch):
    empty = "<html><head><title>&nbsp;</title></head><body><div id=root></div>" + "<script>1</script>" * 60 + "</body></html>"
    site, _ = _run(empty, {"status": "timeout", "url": "https://example.com", "html": "", "status_code": None,
                           "error": "Browser rendering timed out"}, monkeypatch)
    assert site.status == FetchStatus.LIMITED_CONTENT


def test_shell_with_description_is_still_analysed(monkeypatch):
    site, _ = _run(SHELL, {"status": "timeout", "url": "https://example.com", "html": "", "status_code": None,
                           "error": "Browser rendering timed out"}, monkeypatch)
    assert site.status == FetchStatus.OK                       # the description is something to read
    clean_site(site)
    assert site.pages[0].text.startswith("Torpedo7 | Outdoor gear. Shop camping, bikes and snow gear.")


def test_page_description():
    assert page_description(SHELL) == "Torpedo7 | Outdoor gear. Shop camping, bikes and snow gear."
    assert page_description("<html><head><title>Shop</title></head></html>") == "Shop"
    assert page_description("<html><body>no head</body></html>") == ""
    same = '<title>Acme</title><meta property="og:description" content="Acme sells tools">'
    assert page_description(same) == "Acme sells tools"


def test_long_home_text_is_left_alone():
    body = "<p>" + "Real shop text. " * 30 + "</p>"
    site = SiteData(site_id=1, url="x", domain="x", pages=[Page(page_type="home", url="x", html=HEAD + body)])
    clean_site(site)
    assert not site.pages[0].text.startswith("Torpedo7")
