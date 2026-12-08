"""Runs every rule check for one site and returns a RuleResult."""
from ..config import get_config
from ..schema import RuleResult, SiteData
from .gateway import detect_checkout, gateway_evidence, restricted_keyword_hits
from .location import detect_location
from .policy import delivery_text_found, has_contact, has_terms, refund_text_found
from .restricted import find_restricted_hits


def run_rules(site: SiteData) -> RuleResult:
    threshold = get_config()["decision"]["domain_age_days_threshold"]
    age = site.domain_age_days
    hits = find_restricted_hits(site)
    gateways = gateway_evidence(site)
    return RuleResult(
        gateways_found=list(gateways),
        gateway_evidence=gateways,
        checkout_detected=detect_checkout(site),
        has_terms=has_terms(site),
        has_contact=has_contact(site),
        refund_text_found=refund_text_found(site),
        delivery_text_found=delivery_text_found(site),
        domain_age_days=age,
        young_domain=None if age is None else age < threshold,
        declared_location=detect_location(site),
        # Legacy first-pass list (config/gateway_signatures.yaml) plus the category keywords that matched.
        restricted_keyword_hits=sorted(set(restricted_keyword_hits(site)) | {k for h in hits for k in h.keywords}),
        restricted_hits=hits,
    )
