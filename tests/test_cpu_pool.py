"""HTML parsing and rules in worker processes (mris.cpu) give the same results as running them inline."""
import asyncio

from mris import cpu
from mris.pipeline import prepare_site
from mris.schema import Page, SiteData
from mris.scraper.parser import find_page_links

HTML = ('<html><head><title>Shop</title></head><body><h1>Shop</h1>'
        '<a href="/terms">Terms of service</a><a href="https://help.example.com/returns">Return policy</a>'
        '<p>Returns accepted within 30 days. Ships in 3-5 business days.</p>'
        '<footer>Contact us at support@stationeryshop.ca</footer>'
        '<button>Checkout</button><div hidden>secret text</div></body></html>')


def site():
    return SiteData(site_id=0, url="https://example.com", domain="example.com",
                    pages=[Page(page_type="home", url="https://example.com/", html=HTML)])


def test_pool_matches_inline(monkeypatch):
    monkeypatch.setenv("MRIS_CPU_WORKERS", "0")
    inline_site, inline_rules = asyncio.run(cpu.run_cpu(prepare_site, site()))
    inline_links = asyncio.run(cpu.run_cpu(find_page_links, HTML, "https://example.com/", 1, {"example.com"}))

    monkeypatch.setenv("MRIS_CPU_WORKERS", "2")
    try:
        pool_site, pool_rules = asyncio.run(cpu.run_cpu(prepare_site, site()))
        pool_links = asyncio.run(cpu.run_cpu(find_page_links, HTML, "https://example.com/", 1, {"example.com"}))
    finally:
        cpu.shutdown()
    assert pool_rules == inline_rules
    assert pool_site.pages[0].text == inline_site.pages[0].text
    assert "secret text" not in pool_site.pages[0].text
    assert pool_site.pages[0].html == ""                 # raw HTML is dropped after the rules
    assert pool_links == inline_links
    assert pool_rules.has_terms and pool_rules.has_contact and pool_rules.checkout_detected


def test_worker_count(monkeypatch):
    monkeypatch.setenv("MRIS_CPU_WORKERS", "3")
    assert cpu.cpu_workers() == 3
    monkeypatch.setenv("MRIS_CPU_WORKERS", "-1")
    assert 1 <= cpu.cpu_workers() <= 8
