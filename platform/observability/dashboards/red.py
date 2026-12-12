"""Generates red-<service>.json, one RED dashboard per service (T087, Ticket 5.3).

Run `python3 red.py` in this folder after changing it; it writes the JSON files Grafana loads.
RED: the rate of requests, the share that are errors (5xx), and their duration. Each dashboard
marks only its own service's deploys (T086 tags each one service:<name>), for the chosen namespace.
Health checks and metric scrapes are left out: they are the platform asking, not users.

Notifications reads RabbitMQ rather than serving requests, so its rate and errors are email send
attempts and failures; it records no send duration, and its dashboard says so.
"""

import json
from pathlib import Path

PROM = {"type": "prometheus", "uid": "prometheus"}
REQ = "http_server_request_duration_seconds"
NOT_PLATFORM = 'route!~"/healthz|/metrics"'

HTTP_SERVICES = {
    "bff": ("BFF", "The web front: pages, sign-in, selling and checkout. Calls Listings, Orders and Payments."),
    "listings": ("Listings", "Items for sale, search, photos and the hold on an item during checkout."),
    "orders": ("Orders", "Orders: created at checkout, closed when Payments reports the result."),
    "payments": ("Payments", "Stripe PaymentIntents, Stripe's webhooks and sellers' connected accounts."),
}


class Ids:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return self.n


def t(expr, legend="", ref="A"):
    return [{"datasource": PROM, "expr": expr, "legendFormat": legend, "refId": ref}]


# A count is neither good nor bad, so stats without their own thresholds draw in one neutral colour
# (Grafana's default turns anything over 80 red).
NEUTRAL = {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}


def panel(ids, kind, title, targets, x, y, w, h, unit=None, description="", decimals=None, **extra):
    defaults = {"unit": unit} if unit else {}
    if kind == "stat":
        defaults["thresholds"] = NEUTRAL
    field_config = extra.pop("fieldConfig", {"defaults": {}, "overrides": []})
    field_config["defaults"] = {**defaults, **field_config["defaults"]}
    if decimals is not None:
        field_config["defaults"]["decimals"] = decimals
    p = {
        "id": ids(),
        "type": kind,
        "title": title,
        "description": description,
        "datasource": PROM,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": field_config,
        "options": {},
    }
    if kind == "timeseries":
        p["options"] = {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}
    if kind == "stat":
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "area"}
    p.update(extra)
    return p


def row(ids, title, y):
    return {"id": ids(), "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


def error_thresholds(unit="percentunit"):
    return {"defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": [
        {"color": "green", "value": None}, {"color": "orange", "value": 0.01}, {"color": "red", "value": 0.05}]}},
        "overrides": []}


def namespace_variable(metric_selector):
    q = f"label_values({metric_selector}, namespace)"
    return {
        "name": "namespace", "label": "Environment", "type": "query", "datasource": PROM,
        "query": {"query": q, "refId": "ns"}, "definition": q,
        "current": {"text": "sv-dev", "value": "sv-dev"}, "refresh": 1, "sort": 1,
    }


def deploy_annotations(service):
    return {"list": [
        {"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "hide": True,
         "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
        {"datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True, "iconColor": "orange",
         "name": f"{service} deploys",
         "target": {"type": "tags", "tags": ["deploy", f"service:{service}", "env:$namespace"],
                    "matchAny": False, "limit": 100}},
    ]}


def dashboard(service, title, description, panels, variable):
    return {
        "uid": f"sv-red-{service}",
        "title": f"RED: {title}",
        "description": description,
        "tags": ["sorted-vintage", "red", service],
        "timezone": "utc",
        "schemaVersion": 39,
        "version": 1,
        "editable": False,
        "refresh": "30s",
        "time": {"from": "now-6h", "to": "now"},
        "templating": {"list": [variable]},
        "annotations": deploy_annotations(service),
        "links": [{"title": "Checkout path", "type": "link", "url": "/d/sv-checkout", "keepTime": True,
                   "includeVars": True}],
        "panels": panels,
    }


def http_dashboard(service, title, about):
    ids = Ids()
    sel = f'namespace="$namespace", service="{service}", {NOT_PLATFORM}'

    def rate(window="$__rate_interval", by=""):
        return f"sum{by} (rate({REQ}_count{{{sel}}}[{window}])) * 60"

    def errors(window="$__rate_interval", by=""):
        five = f"sum{by} (rate({REQ}_count{{{sel}, status=~\"5..\"}}[{window}]))"
        every = f"sum{by} (rate({REQ}_count{{{sel}}}[{window}]))"
        return f"({five} or {every} * 0) / {every}"

    def quantile(q, window="$__rate_interval", label=""):
        keep = f"le, {label}" if label else "le"
        return f"histogram_quantile({q}, sum by ({keep}) (rate({REQ}_bucket{{{sel}}}[{window}])))"

    by_route = " by (route)"
    panels = [
        row(ids, "Last 5 minutes", 0),
        panel(ids, "stat", "Requests per minute", t(rate("5m")), 0, 1, 8, 4, "none",
              "Requests from users and other services, any status.", decimals=1),
        panel(ids, "stat", "Server errors", t(errors("5m")), 8, 1, 8, 4, "percentunit",
              "Share answered 5xx. A 4xx (a refused sign-in, an item no longer for sale) is the caller's, "
              "not an error here. Empty when there were no requests.",
              decimals=2, fieldConfig=error_thresholds()),
        panel(ids, "stat", "p95 duration", t(quantile(0.95, "5m")), 16, 1, 8, 4, "s",
              "95% of requests finished within this, across all routes."),
        row(ids, "Rate", 5),
        panel(ids, "timeseries", "Requests per minute, by route", t(rate(by=by_route), "{{route}}"),
              0, 6, 12, 8, "reqpm"),
        panel(ids, "timeseries", "Requests per minute, by status",
              t(f"sum by (status) (rate({REQ}_count{{{sel}}}[$__rate_interval])) * 60", "{{status}}"),
              12, 6, 12, 8, "reqpm", "2xx answered, 3xx redirected, 4xx refused, 5xx failed."),
        row(ids, "Errors", 14),
        panel(ids, "timeseries", "Server errors, all routes", t(errors(), "5xx share"), 0, 15, 12, 8,
              "percentunit", "Share of requests answered 5xx.", fieldConfig=error_thresholds()),
        panel(ids, "timeseries", "Server errors, by route", t(errors(by=by_route), "{{route}}"), 12, 15, 12, 8,
              "percentunit", "Only routes with requests in the window show; a route at 100% with little "
              "traffic may be one failure."),
        row(ids, "Duration", 23),
        panel(ids, "timeseries", "Duration, all routes",
              [{"datasource": PROM, "refId": "A", "legendFormat": "p50", "expr": quantile(0.5)},
               {"datasource": PROM, "refId": "B", "legendFormat": "p95", "expr": quantile(0.95)},
               {"datasource": PROM, "refId": "C", "legendFormat": "p99", "expr": quantile(0.99)}],
              0, 24, 12, 8, "s", "Percentiles come from histogram buckets, so they are estimates."),
        panel(ids, "timeseries", "p95 duration, by route", t(quantile(0.95, label="route"), "{{route}}"),
              12, 24, 12, 8, "s"),
    ]
    variable = namespace_variable(f'{REQ}_count{{service="{service}"}}')
    return dashboard(service, title, f"{about} Rate, errors and duration, with its deploys marked (T087).",
                     panels, variable)


def notifications_dashboard():
    ids = Ids()
    sel = 'namespace="$namespace"'
    m = "notifications_emails_total"

    def failed_share(window="$__rate_interval", by=""):
        failed = f'sum{by} (rate({m}{{{sel}, result="failed"}}[{window}]))'
        every = f"sum{by} (rate({m}{{{sel}}}[{window}]))"
        return f"({failed} or {every} * 0) / {every}"

    panels = [
        row(ids, "Last hour", 0),
        panel(ids, "stat", "Emails sent", t(f'sum(increase({m}{{{sel}, result="sent"}}[1h]))'), 0, 1, 8, 4,
              "none", "Send attempts that succeeded. Each paid order sends two: buyer and seller.", decimals=0),
        panel(ids, "stat", "Failed sends", t(failed_share("1h")), 8, 1, 8, 4, "percentunit",
              "Share of send attempts that failed. Empty when there were none.",
              decimals=2, fieldConfig=error_thresholds()),
        panel(ids, "text", "Duration", [], 16, 1, 8, 4,
              options={"mode": "markdown", "content":
                       "No send duration is recorded: a slow send delays the queue, not a user. "
                       "Tempo's spans show the time per email."}),
        row(ids, "Rate", 5),
        panel(ids, "timeseries", "Send attempts per minute, by email and result",
              t(f"sum by (template, result) (rate({m}{{{sel}}}[$__rate_interval])) * 60",
                "{{template}} {{result}}"),
              0, 6, 24, 8, "none"),
        row(ids, "Errors", 14),
        panel(ids, "timeseries", "Failed sends, by email", t(failed_share(by=" by (template)"), "{{template}}"),
              0, 15, 24, 8, "percentunit", "Share of attempts that failed (mail server down, unknown user).",
              fieldConfig=error_thresholds()),
    ]
    about = "Buyer and seller emails sent from paid-order events."
    return dashboard("notifications", "Notifications",
                     f"{about} Send rate and failures, with its deploys marked (T087).",
                     panels, namespace_variable(m))


def all_dashboards():
    out = {s: http_dashboard(s, title, about) for s, (title, about) in HTTP_SERVICES.items()}
    out["notifications"] = notifications_dashboard()
    return out


if __name__ == "__main__":
    here = Path(__file__).parent
    for service, d in all_dashboards().items():
        (here / f"red-{service}.json").write_text(json.dumps(d, indent=2) + "\n")
        print(f"red-{service}.json")
