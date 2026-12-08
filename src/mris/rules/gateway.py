"""Payment gateway and checkout detection. Owner: Member 3.

Gateways: config/gateway_signatures.yaml lists, per provider, code patterns (SDK domains, widget names) and a name
pattern. Code patterns are searched in the site's own code (script / iframe / link / form addresses, meta tags, class
and id names, data-* attribute names, inline scripts); the name is searched only in payment icons and payment links.
A provider's script usually loads only on the real checkout page, after something is in the cart, which the crawler
does not reach; the icons, links and settings on the other pages are what remains visible.
"""
import re
from functools import lru_cache
from typing import Dict, List, Tuple
from ..config import get_signatures
from ..schema import SiteData

from bs4 import BeautifulSoup

CODE, ICON = "site code", "payment icon or link"
_PAYMENT_CONTEXT = re.compile(r"pay|card|wallet|checkout|tender|method")
# Settings in inline scripts such as "paymentProvider":"stripe,atome" (bang-olufsen.com).
_PROVIDER_SETTING = re.compile(r"payment_?providers?\W{1,8}([a-z0-9_, -]{2,80})")


@lru_cache(maxsize=1)
def _patterns() -> List[Tuple[str, List[str], "re.Pattern | None"]]:
    out = []
    for provider, spec in get_signatures()["gateways"].items():
        name = spec.get("name")
        out.append((provider, [c.lower() for c in spec.get("code", [])],
                    re.compile(rf"(?<![a-z])(?:{name})(?![a-z])") if name else None))
    return out


def _collect(site: SiteData) -> Tuple[List[str], List[str]]:
    """(code evidence, payment icon / link evidence), all lowercase."""
    code, icons = [], []
    for page in site.pages:
        soup = BeautifulSoup(page.html or "", "lxml")      # lxml: several times faster than html.parser
        for el in soup.find_all(True):
            attrs = el.attrs
            if el.name in ("script", "iframe") and attrs.get("src"):
                code.append(str(attrs["src"]).lower())
            elif el.name == "form" and attrs.get("action"):
                code.append(str(attrs["action"]).lower())
            elif el.name == "link" and attrs.get("href"):
                code.append(str(attrs["href"]).lower())
            # Skip http-equiv tags: a Content-Security-Policy lists the hosts a page may load, not the ones it uses.
            elif el.name == "meta" and not attrs.get("http-equiv"):
                code.extend(str(attrs[k]).lower() for k in ("name", "id", "property", "content") if attrs.get(k))
            elif el.name == "img":
                icons.append(" ".join(str(attrs.get(k, "")) for k in ("src", "alt", "title")).lower())
            elif el.name == "a" and attrs.get("href"):
                icons.append(str(attrs["href"]).lower())
            if el.name == "script" and el.string:
                code.append(el.string.lower())
            code.extend(c.lower() for c in attrs.get("class", []))
            if attrs.get("id"):
                code.append(str(attrs["id"]).lower())
            code.extend(k.lower() for k in attrs if k.startswith("data-"))
    return code, [i for i in icons if _PAYMENT_CONTEXT.search(i)]


def gateway_evidence(site: SiteData) -> Dict[str, str]:
    """{provider: where it was found}: "site code" (wired into the page) or "payment icon or link"."""
    code, icons = _collect(site)
    settings = " ".join(m.group(1) for c in code if "payment" in c for m in _PROVIDER_SETTING.finditer(c))
    found: Dict[str, str] = {}
    for provider, needles, name in _patterns():
        if any(n in c for n in needles for c in code) or (name and name.search(settings)):
            found[provider] = CODE
        elif name and any(name.search(i) for i in icons):
            found[provider] = ICON
    return dict(sorted(found.items()))


def detect_gateways(site: SiteData) -> List[str]:
    """Provider ids found anywhere (see gateway_evidence for where)."""
    return list(gateway_evidence(site))


# def detect_checkout(site: SiteData) -> bool:
#     """True if the site looks able to take payments (cart or checkout elements)."""
#     sig = get_signatures()["checkout_signals"]
#     text = " ".join((p.text or p.html).lower() for p in site.pages)
#     has_cart = any(w in text for w in sig["cart_words"])
#     has_checkout = any(w in text for w in sig["checkout_words"]) or any(p.page_type == "checkout" for p in site.pages)
#     has_payment_frame = "<iframe" in " ".join(p.html.lower() for p in site.pages) and "pay" in " ".join(p.html.lower() for p in site.pages)
#     return has_cart or has_checkout or has_payment_frame

def _is_control(tag) -> bool:
    """Same as the CSS selector a[href], button, input[type=submit] (type compared case-insensitively, as in HTML)."""
    return ((tag.name == "a" and tag.has_attr("href")) or tag.name == "button"
            or (tag.name == "input" and str(tag.get("type", "")).lower() == "submit"))


def detect_checkout(site: SiteData) -> bool:
    """Detect checkout pages and usable cart or checkout controls."""
    signals = get_signatures()["checkout_signals"]
    checkout_labels = set(signals["cart_words"] + signals["checkout_words"])

    for page in site.pages:
        if page.page_type == "checkout":
            return True

        soup = BeautifulSoup(page.html, "lxml")

        # Check labels on links, buttons, and submit inputs.
        for control in soup.find_all(_is_control):
            if control.has_attr("disabled") or control.get("aria-disabled") == "true":
                continue

            if control.name == "input":
                label = control.get("value", "")
            else:
                label = control.get_text(" ")

            normalized_label = " ".join(label.lower().split())
            if normalized_label in checkout_labels:
                return True

    return False


def restricted_keyword_hits(site: SiteData) -> List[str]:
    words = get_signatures()["restricted_keywords"]
    text = " ".join((p.text or p.html).lower() for p in site.pages)
    return sorted(w for w in words if w in text)
