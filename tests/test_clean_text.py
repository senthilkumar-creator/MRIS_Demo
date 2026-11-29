"""Text selection for the LLM: which parts of each page fit in the character budget."""
from mris.processing.clean import _policy_passages, text_for_llm
from mris.schema import Page, SiteData

MENU = "Skip to main content Free shipping on orders over $100 Shoes Boots Sneakers Sandals Bags Accessories Sale " * 3
FILLER = "Our team loves helping customers find the perfect fit for every season and occasion. " * 12
# Laid out like a real return FAQ: the return window comes early, a refund-heavy processing note comes later.
RETURN_PAGE = (
    MENU + FILLER
    + "Returns are accepted within 30 days from the purchase date. "
    + "All merchandise must be unworn and in the same condition it was received. "
    + FILLER
    + "Refund processing: once your return is processed, you will receive a refund to the original payment. "
    + "Refunded amounts exclude shipping. Refunds may take time to appear. "
    + FILLER
)


def site(*pages):
    return SiteData(site_id=0, url="https://shop.example.com", domain="shop.example.com",
                    pages=[Page(page_type=t, url=f"https://shop.example.com/{t}", text=x) for t, x in pages])


def test_return_window_and_conditions_beat_repeated_refund_words():
    out = _policy_passages(RETURN_PAGE, 400, "refund")
    assert "within 30 days" in out
    assert "unworn" in out


def test_whole_share_is_used_when_it_fits_more_than_one_passage():
    out = _policy_passages(RETURN_PAGE, 700, "refund")
    assert len(out) > 450                       # previously one 350-character passage, whatever the share
    assert len(out) <= 700
    assert "within 30 days" in out and "Refund processing" in out


def test_passages_start_at_sentence_boundaries():
    out = _policy_passages(RETURN_PAGE, 400, "refund")
    assert out.startswith(("Returns are accepted", "All merchandise", "Our team"))


def test_budget_respected_and_menu_removed_from_policy_pages():
    s = site(("home", MENU + "We sell shoes and boots. " * 40), ("refund", RETURN_PAGE),
             ("contact", MENU + "Email us at help@example.com."))
    out = text_for_llm(s, 3000)
    assert len(out) <= 3000
    refund_part = out.split("[REFUND PAGE]\n", 1)[1].split("\n\n[", 1)[0]
    assert "Skip to main content" not in refund_part
    assert "within 30 days" in refund_part


def test_space_unused_by_short_pages_goes_to_policy_pages():
    shipping = "Orders ship within 2 business days. Delivery takes 4-5 business days with tracking. " * 30
    s = site(("home", "We sell shoes. " * 200), ("refund", RETURN_PAGE), ("shipping", shipping),
             ("contact", "Email us at help@example.com."))
    out = text_for_llm(s, 3000)
    # The contact page needs about 30 characters of its share; the rest must go to refund and shipping.
    assert 2900 <= len(out) <= 3000


def test_pages_keep_their_original_order():
    s = site(("home", "We sell shoes. " * 50), ("terms", "Terms of use apply. " * 50),
             ("refund", RETURN_PAGE), ("contact", "Email us."))
    out = text_for_llm(s, 3000)
    assert out.index("[HOME PAGE]") < out.index("[TERMS PAGE]") < out.index("[REFUND PAGE]") < out.index("[CONTACT PAGE]")


def test_refund_page_mostly_about_shipping_still_yields_return_rules():
    ship = ("Orders usually ship within 1-2 business days. Priority mail arrives within 3-5 business days. "
            "Delivery estimates range from 5-7 days. Tracking is included with every shipping option. ")
    page = (ship * 6 + "We do not accept any returns on orders that are over 6 months old. "
            "There is a 5% restocking fee for returned orders over $500. Returns are store credit only. " + ship * 6)
    out = _policy_passages(page, 400, "refund")
    assert "6 months" in out and "restocking" in out


def test_combined_shipping_and_returns_page_keeps_both_topics_when_no_shipping_page():
    ship = "Orders usually ship within 1-2 business days. Delivery estimates range from 5-7 days with tracking. "
    rules = "We do not accept returns on orders over 6 months old. There is a 5% restocking fee. "
    page = ship * 8 + rules + "Our team is happy to help with any question you have about your order today. " * 10
    out = text_for_llm(site(("home", "We sell electronics. " * 100), ("refund", page)), 3000)
    refund_part = out.split("[REFUND PAGE]\n", 1)[1]
    assert "restocking" in refund_part and "business days" in refund_part
    assert len(out) <= 3000
