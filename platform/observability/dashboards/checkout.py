"""Generates checkout.json, the checkout-path dashboard (T087, Ticket 4.4).

Run `python3 checkout.py > checkout.json` after changing it; the JSON is what Grafana loads.
One purchase in order: the BFF's checkout, Listings' hold, Orders' order, Payments' PaymentIntent,
Stripe's webhook, the result back to Orders, the item sold, then the emails. Deploys (T086) show as
annotations from the `deploy` tag, for the chosen namespace.
"""

import json

PROM = {"type": "prometheus", "uid": "prometheus"}
NS = 'namespace="$namespace"'
REQ = "http_server_request_duration_seconds"

# (service, route) for each POST in one purchase, in the order they happen.
HOPS = [
    ("bff", "/checkout/{listing_id}"),
    ("listings", "/listings/{id}/reservations"),
    ("orders", "/orders"),
    ("payments", "/payment-intents"),
    ("payments", "/webhooks/stripe"),
    ("orders", "/orders/{order_id}/payment-result"),
    ("listings", "/reservations/{id}/consume"),
]


def hop_selector(service: str, route: str) -> str:
    return f'{NS}, service="{service}", method="POST", route="{route}"'


def by_hop(expr) -> list[dict]:
    """One query per hop, so each line is one step of the purchase."""
    return [
        {"datasource": PROM, "expr": expr(hop_selector(s, r)), "legendFormat": f"{s} {r}", "refId": chr(65 + i)}
        for i, (s, r) in enumerate(HOPS)
    ]


BFF = hop_selector(*HOPS[0])


def rate(sel: str, window: str = "$__rate_interval") -> str:
    return f"sum(rate({REQ}_count{{{sel}}}[{window}])) * 60"


def errors(sel: str, window: str = "$__rate_interval") -> str:
    return (
        f'(sum(rate({REQ}_count{{{sel}, status=~"5.."}}[{window}])) or vector(0)) '
        f"/ sum(rate({REQ}_count{{{sel}}}[{window}]))"
    )


def p95(sel: str, window: str = "$__rate_interval") -> str:
    return f"histogram_quantile(0.95, sum by (le) (rate({REQ}_bucket{{{sel}}}[{window}])))"


_ids = iter(range(1, 100))


def panel(kind, title, targets, x, y, w, h, unit=None, description="", **extra):
    p = {
        "id": next(_ids),
        "type": kind,
        "title": title,
        "description": description,
        "datasource": PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": {"defaults": {"unit": unit} if unit else {}, "overrides": []},
        "options": {},
    }
    if kind == "timeseries":
        p["options"] = {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}
    if kind == "stat":
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area"}
    p.update(extra)
    return p


def row(title, y):
    return {"id": next(_ids), "type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def t(expr, legend="", ref="A"):
    return [{"datasource": PROM, "expr": expr, "legendFormat": legend, "refId": ref}]


panels = [
    row("Checkout at the front door (BFF)", 0),
    panel("stat", "Checkouts per minute", t(rate(BFF, "5m")), 0, 1, 6, 4, "none",
          "POST /checkout/{listing_id} at the BFF, last 5 minutes, any status.", decimals=1),
    panel("stat", "Checkout server errors", t(errors(BFF, "5m")), 6, 1, 6, 4, "percentunit",
          "Share of BFF checkouts answered 5xx, last 5 minutes. A declined card is not an error.",
          decimals=1, fieldConfig={"defaults": {"unit": "percentunit", "thresholds": {"mode": "absolute", "steps": [
              {"color": "green", "value": None}, {"color": "orange", "value": 0.01}, {"color": "red", "value": 0.05}]}},
              "overrides": []}),
    panel("stat", "Checkout p95", t(p95(BFF, "5m")), 12, 1, 6, 4, "s",
          "95th percentile of the BFF's checkout, last 5 minutes."),
    panel("stat", "Emails sent, last hour",
          t(f'sum(increase(notifications_emails_total{{{NS}, result="sent"}}[1h]))'), 18, 1, 6, 4, "none",
          "Buyer and seller emails Notifications sent in the last hour.", decimals=0),
    panel("timeseries", "BFF checkouts per minute, by status",
          t(f"sum by (status) (rate({REQ}_count{{{BFF}}}[$__rate_interval])) * 60", "{{status}}"),
          0, 5, 12, 8, "none", "200 is a checkout page with a payment form; 303 a redirect (sign-in, or the item "
          "is no longer for sale); 5xx a failure."),
    panel("timeseries", "BFF checkout latency",
          [{"datasource": PROM, "refId": "A", "legendFormat": "p95", "expr": p95(BFF)},
           {"datasource": PROM, "refId": "B", "legendFormat": "p50",
            "expr": f"histogram_quantile(0.5, sum by (le) (rate({REQ}_bucket{{{BFF}}}[$__rate_interval])))"}],
          12, 5, 12, 8, "s"),
    row("Each step of a purchase", 13),
    panel("timeseries", "Requests per minute, by step", by_hop(rate), 0, 14, 8, 9, "none",
          "One line per POST in a purchase, in order. A step that drops to 0 while the BFF still "
          "takes checkouts is where purchases stop (a silent Stripe forwarder shows as no webhooks)."),
    panel("timeseries", "Server errors, by step", by_hop(errors), 8, 14, 8, 9, "percentunit",
          "Share of 5xx answers at each step."),
    panel("timeseries", "p95 latency, by step", by_hop(p95), 16, 14, 8, 9, "s",
          "The BFF's checkout includes Listings, Orders and Payments, and Payments includes Stripe."),
    row("After payment", 23),
    panel("timeseries", "Emails per minute",
          t(f"sum by (template, result) (rate(notifications_emails_total{{{NS}}}[$__rate_interval])) * 60",
            "{{template}} {{result}}"),
          0, 24, 12, 8, "none", "Confirmation to the buyer and sale email to the seller, once each paid order."),
    panel("timeseries", "Stripe webhooks per minute, by status",
          t(f'sum by (status) (rate({REQ}_count{{{hop_selector("payments", "/webhooks/stripe")}}}[$__rate_interval])) * 60',
            "{{status}}"),
          12, 24, 12, 8, "none",
          "Payment events Stripe sends through the forwarder. 400 is a refused signature; none at all while "
          "checkouts continue means the forwarder is silent (reconciliation then pays orders minutes late)."),
]

dashboard = {
    "uid": "sv-checkout",
    "title": "Checkout path",
    "description": "One purchase from the BFF to the emails, with deploys marked (T087, Ticket 4.4).",
    "tags": ["sorted-vintage", "checkout"],
    "timezone": "utc",
    "schemaVersion": 39,
    "version": 1,
    "editable": False,
    "refresh": "30s",
    "time": {"from": "now-6h", "to": "now"},
    "templating": {"list": [{
        "name": "namespace", "label": "Environment", "type": "query", "datasource": PROM,
        "query": {"query": f'label_values({REQ}_count{{service="bff"}}, namespace)', "refId": "ns"},
        "definition": f'label_values({REQ}_count{{service="bff"}}, namespace)',
        "current": {"text": "sv-dev", "value": "sv-dev"}, "refresh": 1, "sort": 1,
    }]},
    "annotations": {"list": [
        {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
         "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
        {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "iconColor": "orange",
         "name": "Deploys", "target": {"type": "tags", "tags": ["deploy", "env:$namespace"], "matchAny": False,
                                       "limit": 100}},
    ]},
    "panels": panels,
}

if __name__ == "__main__":
    print(json.dumps(dashboard, indent=2))
