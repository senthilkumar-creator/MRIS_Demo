"""Shared data contract. Everyone imports these models; change them only through a pull request.

Flow of data between modules:
  scraper  -> SiteData (pages + fetch status)
  rules    -> RuleResult
  llm      -> LLMResult
  decision -> SiteResult  (what the API returns; follows the example JSON in the project proposal)
"""
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class Decision(str, Enum):
    NO_HUMAN_REVIEW = "NO_HUMAN_REVIEW"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class FetchStatus(str, Enum):
    OK = "ok"
    LIMITED_CONTENT = "limited_content"   # little static HTML (e.g. JavaScript-only site)
    BLOCKED = "blocked"                   # explicit robots Disallow or HTTP access denial
    ROBOTS_UNAVAILABLE = "robots_unavailable"  # robots policy unknown; fail closed
    TIMEOUT = "timeout"
    DNS_ERROR = "dns_error"
    SSL_ERROR = "ssl_error"
    NOT_FOUND = "not_found"
    INVALID_URL = "invalid_url"
    ERROR = "error"


# ---------- API input ----------
class AssessRequest(BaseModel):
    urls: List[str] = Field(..., min_length=1, max_length=20000)
    # Optional: the MCC each merchant declared (for example in its application), keyed by URL as given in urls.
    # When present, the product / industry match compares the site with the declared industry.
    declared_mcc: Dict[str, str] = Field(default_factory=dict)


# ---------- scraper output ----------
class Page(BaseModel):
    page_type: str                  # home, terms, refund, shipping, contact, checkout, other
    url: str
    html: str = ""
    text: str = ""                  # cleaned visible text (filled by processing)


class SiteData(BaseModel):
    site_id: int
    url: str
    domain: str = ""
    status: FetchStatus = FetchStatus.OK
    error: Optional[str] = None
    elapsed_seconds: float = 0.0
    pages: List[Page] = []
    domain_age_days: Optional[int] = None   # None = unknown


# ---------- rule layer output ----------
class RestrictedHit(BaseModel):
    """Restricted-goods keyword matches for one category (config/restricted_goods.yaml), from all crawled pages."""
    category: str                           # category id, e.g. "tobacco"
    count: int = 0                          # number of matches on the site
    keywords: List[str] = []                # distinct words matched
    pages: List[str] = []                   # page types the matches were on
    snippets: List[str] = []                # short text around the first matches (shown to the LLM)


class RuleResult(BaseModel):
    gateways_found: List[str] = []
    gateway_evidence: Dict[str, str] = {}   # provider -> "site code" or "payment icon or link"
    checkout_detected: bool = False
    has_terms: bool = False
    has_contact: bool = False
    refund_text_found: bool = False         # any refund / return wording on the site
    delivery_text_found: bool = False       # any shipping / delivery wording on the site
    domain_age_days: Optional[int] = None
    young_domain: Optional[bool] = None
    declared_location: Optional[str] = None
    restricted_keyword_hits: List[str] = []
    restricted_hits: List[RestrictedHit] = []   # per category, with snippets (hybrid restricted-goods check)


# ---------- LLM layer output ----------
class FieldJudgement(BaseModel):
    value: Optional[bool] = None            # True = risk present
    confidence: float = 0.0                 # 0..1
    evidence: str = ""                      # short quote from the page (checked against the text the model saw)
    reason: str = ""                        # why the code decided this, from the extracted facts


class RefundFacts(BaseModel):
    """Facts the model extracted from the refund policy; llm/judgements.py decides ambiguity from them."""
    window_days: Optional[int] = None       # days customers have to return; None = not stated
    process_stated: Optional[bool] = None   # the text explains how to request a return / refund
    discretionary: Optional[bool] = None    # "refunds at our discretion" without clear criteria
    final_sale: Optional[bool] = None       # clearly stated: all sales final / nothing refundable
    contradiction: Optional[bool] = None    # two statements about refunds contradict each other


class DeliveryFacts(BaseModel):
    """Facts the model extracted about delivery times; llm/judgements.py decides the risk from them."""
    days_max: Optional[int] = None          # longest standard delivery time stated, in days; None = not stated
    preorder: Optional[bool] = None         # sells pre-order / backorder items
    preorder_dates_given: Optional[bool] = None


class LLMResult(BaseModel):
    industry_id: Optional[int] = None       # number from config/industries.yaml
    industry: str = ""                      # description from the lookup table
    mcc: Optional[str] = None               # from the lookup table, never invented by the model
    naics: Optional[str] = None
    physical_goods: Optional[bool] = None   # from the lookup table
    high_risk_category: bool = False        # from the lookup table
    industry_confidence: float = 0.0
    product_matches_industry: Optional[bool] = None
    product_match_confidence: float = 0.0
    refund_ambiguous: FieldJudgement = FieldJudgement()
    delivery_risk: FieldJudgement = FieldJudgement()
    restricted_goods: FieldJudgement = FieldJudgement()
    asked: List[str] = []                   # fields the model was asked about (others are decided by rules)
    valid: bool = True                      # False if the model output could not be parsed
    error: Optional[str] = None
    # ---- facts and evidence behind the answers (internal; summarised into the output's text fields) ----
    industry_alt_id: Optional[int] = None   # second industry for mixed catalogs
    industry_alt: str = ""
    industry_evidence: str = ""             # product words copied from the page
    off_category_products: List[str] = []   # products outside the chosen (or declared) industry
    restricted_categories: List[str] = []   # category ids the model says the site sells (known ids only)
    declared_mcc: Optional[str] = None      # what the merchant declared, if given
    declared_industry: str = ""             # table name(s) for the declared MCC; "" if the MCC is not in the table
    refund_facts: RefundFacts = RefundFacts()
    delivery_facts: DeliveryFacts = DeliveryFacts()
    notes: List[str] = []                   # evidence / consistency checks that lowered confidence


# ---------- final result: same structure as the example JSON in the proposal ----------
class IndustryClassification(BaseModel):
    mcc: Optional[str] = None
    naics: Optional[str] = None
    description: str = ""
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)


class ProductIndustryMatch(BaseModel):
    is_match: Optional[bool] = None
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    details: str = ""


class RiskFlags(BaseModel):
    missing_terms_of_service: bool = False
    ambiguous_refund_policy: bool = False
    delayed_delivery: bool = False
    restricted_goods: bool = False
    missing_contact_info: bool = False


class RiskConfidence(BaseModel):
    ambiguous_refund_policy: Optional[float] = Field(
        default=None, ge=0.0, le=1.0
    )
    delayed_delivery: Optional[float] = Field(
        default=None, ge=0.0, le=1.0
    )
    restricted_goods: Optional[float] = Field(
        default=None, ge=0.0, le=1.0
    )


class BusinessInfo(BaseModel):
    domain_age_days: Optional[int] = None
    location: Optional[str] = None


class SiteResult(BaseModel):
    url: str
    routing_decision: Decision
    requires_human_review: bool
    review_reasons: List[str] = []
    has_working_checkout: bool = False
    detected_gateways: List[str] = []
    gateway_evidence: Dict[str, str] = {}   # where each gateway was found (rules/gateway.py)
    industry_classification: IndustryClassification = IndustryClassification()
    product_industry_match: ProductIndustryMatch = ProductIndustryMatch()
    risk_flags: RiskFlags = RiskFlags()
    risk_confidence: RiskConfidence = Field(default_factory=RiskConfidence)
    business_info: BusinessInfo = BusinessInfo()
    llm_validation_notes: str = ""
    # extra fields (not in the proposal example) so failures are visible
    fetch_status: FetchStatus = FetchStatus.OK
    error: Optional[str] = None


class AssessResponse(BaseModel):
    count: int
    elapsed_seconds: float
    results: List[SiteResult]
