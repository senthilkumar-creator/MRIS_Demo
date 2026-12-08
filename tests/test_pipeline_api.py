"""End-to-end test: a tiny local web server stands in for merchant sites; the mock LLM stands in for the model."""
import http.server
import threading
from fastapi.testclient import TestClient

from mris.api import app

GOOD = b"""<html><body><h1>Good Shop</h1><a href="/terms">Terms of Service</a> <a href="/contact">Contact</a>
<a href="/refund">Refund policy</a><button>Add to cart</button><p>We refund within 30 days. Shipping takes 3 days.</p>
%s</body></html>""" % (b"<p>filler text</p>" * 60)
TERMS = b"<html><body>Terms of service text</body></html>"
CONTACT = b"<html><body>Email us at help@goodshop.test</body></html>"
REFUND = b"<html><body>Refund within 30 days of purchase.</body></html>"
BARE = b"<html><body><h1>Bare shop</h1>" + b"<p>nothing here</p>" * 60 + b"</body></html>"


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        pages = {"/good": GOOD, "/terms": TERMS, "/contact": CONTACT, "/refund": REFUND, "/bare": BARE}
        body = pages.get(self.path)
        self.send_response(200 if body else 404)
        self.end_headers()
        self.wfile.write(body or b"not found")

    def log_message(self, *a):
        pass


def test_assess_endpoint_end_to_end():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    client = TestClient(app)
    assert client.get("/health").json() == {"status": "ok"}

    r = client.post("/assess", json={"urls": [base + "/good", base + "/bare", "not a url", base + "/good"]})
    assert r.status_code == 200
    data = r.json()
    assert data["count"] == 3                       # duplicate removed
    # Validate the batch JSON response.
    assert set(data) == {"count", "elapsed_seconds", "results"}
    assert data["count"] == len(data["results"])
    assert isinstance(data["elapsed_seconds"], (int, float))
    assert data["elapsed_seconds"] >= 0

    # Validate the JSON structure for every assessed website.
    for result in data["results"]:
        assert set(result) == {
            "url",
            "routing_decision",
            "requires_human_review",
            "review_reasons",
            "has_working_checkout",
            "detected_gateways",
            "industry_classification",
            "product_industry_match",
            "risk_flags",
            "risk_confidence",
            "business_info",
            "llm_validation_notes",
            "fetch_status",
            "error",
        }

        assert result["requires_human_review"] == (
            result["routing_decision"] == "HUMAN_REVIEW"
        )

        assert set(result["risk_confidence"]) == {
            "ambiguous_refund_policy",
            "delayed_delivery",
            "restricted_goods",
        }

        for score in result["risk_confidence"].values():
            assert score is None or 0.0 <= score <= 1.0

    by_url = {x["url"]: x for x in data["results"]}
    assert by_url[base + "/good"]["routing_decision"] == "NO_HUMAN_REVIEW"
    assert by_url[base + "/bare"]["routing_decision"] == "HUMAN_REVIEW"
    flags = by_url[base + "/bare"]["risk_flags"]
    assert flags["missing_terms_of_service"] and flags["ambiguous_refund_policy"] and flags["missing_contact_info"]
    assert by_url[base + "/good"]["industry_classification"]["mcc"] == "5399"
    assert by_url["not a url"]["fetch_status"] == "invalid_url"
    # Successful assessments should expose LLM confidence.
    good = by_url[base + "/good"]

    assert good["risk_confidence"]["ambiguous_refund_policy"] is not None
    assert good["risk_confidence"]["delayed_delivery"] is not None
    assert good["risk_confidence"]["restricted_goods"] is not None

    # Invalid URLs should not contain LLM confidence scores.
    invalid = by_url["not a url"]

    assert invalid["requires_human_review"] is True
    assert invalid["routing_decision"] == "HUMAN_REVIEW"

    assert all(
        score is None
        for score in invalid["risk_confidence"].values()
    )

    csv = client.post("/assess?format=csv", json={"urls": [base + "/good"]})
    assert csv.headers["content-type"].startswith("text/csv") and "NO_HUMAN_REVIEW" in csv.text and "flag_missing_terms_of_service" in csv.text
    srv.shutdown()


def test_dashboard_page_is_rechecked_and_links_versioned_assets():
    """After an update, browsers must not keep showing the old dashboard page (seen on the Azure demo)."""
    r = TestClient(app).get("/ui")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    assert "/assets/app.js?v=" in r.text and "/assets/style.css?v=" in r.text
