"""Generates log-patterns.json, new log patterns and correlation verdicts beside deploys (T217).

Run `python3 log-patterns.py > log-patterns.json` after changing it; the JSON is what Grafana loads.
The correlator in sv-dev groups log lines into patterns every 5 minutes, and names the change behind
an SLO alert (Project 2, infra specs/002-change-correlation). Deploys (T086) show as annotations from
the `deploy` tag, for the chosen environment.

Two labels are easy to get wrong:
  exported_service  the service whose lines were mined. Its metrics carry their own `service` label,
                    and the ServiceMonitor does not set honorLabels, so Prometheus keeps `service` for
                    the scraped Service (always "correlator") and renames the metric's own label.
  env               the environment the lines came from. `namespace` is where the correlator runs,
                    always sv-dev.
No metric has a version label: which release a pattern came with is read from the deploy marks.
"""

import json

PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
GRAFANA = {"type": "grafana", "uid": "-- Grafana --"}
ENV = 'env="$namespace"'
ENVIRONMENTS = 'label_values(http_server_request_duration_seconds_count{service="bff"}, namespace)'
CYCLE = "5m"  # the miner's interval: a shorter step would draw empty gaps between its cycles
LAST_SUCCESS = "correlator_miner_last_success_timestamp_seconds"

VERDICTS = '{namespace="sv-dev", service="correlator"} |= `correlation_verdict` | json | event=`correlation_verdict`'
DEPLOYS = '{namespace="argocd", service="argocd-notifications", event="deployed"}'

_ids = iter(range(1, 100))


def t(expr, legend="", ref="A"):
    return [{"datasource": PROM, "expr": expr, "legendFormat": legend, "refId": ref}]


def logs(expr):
    return [{"datasource": LOKI, "expr": expr, "queryType": "range", "maxLines": 200, "refId": "A"}]


def increase(metric, sel=ENV, window="$__rate_interval", by=""):
    return f"sum{by} (increase({metric}{{{sel}}}[{window}]))"


# A count is neither good nor bad, so stats without their own thresholds draw in one neutral colour
# (Grafana's default turns anything over 80 red).
def steps(*pairs):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in pairs]}


NEUTRAL = steps(("blue", None))
# Two missed cycles are worth a look, three are a fault.
FRESHNESS = steps(("green", None), ("orange", 600), ("red", 900))


def panel(kind, title, targets, x, y, w, h, unit="none", description="", empty="", overrides=(), **defaults):
    """`empty` is what the panel says while there is nothing to show."""
    p = {
        "id": next(_ids),
        "type": kind,
        "title": title,
        "description": description,
        "datasource": targets[0]["datasource"],
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "targets": targets,
        "fieldConfig": {"defaults": {"unit": unit, "noValue": empty, **defaults}, "overrides": list(overrides)},
        "options": {},
    }
    if kind == "timeseries":
        p["options"] = {"legend": {"displayMode": "list", "placement": "bottom"},
                        "tooltip": {"mode": "multi", "sort": "desc"}}
    if kind == "stat":
        p["options"] = {"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "value", "graphMode": "none"}
        p["fieldConfig"]["defaults"].setdefault("thresholds", NEUTRAL)
    if kind == "table":
        p["options"] = {"showHeader": True, "cellHeight": "sm"}
    return p


def per_cycle(title, targets, x, y, w, h, description, empty):
    """Bars, one per miner cycle: the counters move once every 5 minutes, not continuously."""
    p = panel("timeseries", title, targets, x, y, w, h, "none", description, empty, decimals=0, min=0,
              custom={"drawStyle": "bars", "fillOpacity": 60, "stacking": {"mode": "normal", "group": "A"}})
    p["interval"] = CYCLE
    return p


def json_table(p, fields):
    """Turns JSON log lines into columns: `fields` maps a field to its heading, in order."""
    p["transformations"] = [
        {"id": "extractFields", "options": {"source": "Line", "format": "json", "replace": True, "keepTime": True}},
        {"id": "filterFieldsByName", "options": {"include": {"names": list(fields)}}},
        {"id": "organize", "options": {"indexByName": {f: i for i, f in enumerate(fields)}, "renameByName": fields,
                                       "excludeByName": {}}},
    ]
    return p


def column(heading, **properties):
    return {"matcher": {"id": "byName", "options": heading},
            "properties": [{"id": k.replace("__", "."), "value": v} for k, v in properties.items()]}


def row(title, y):
    return {"id": next(_ids), "type": "row", "title": title, "collapsed": False,
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}, "panels": []}


NOTHING_MINED = "No lines mined yet for this environment"
NO_VERDICTS = "No correlation verdicts in this time range"
# Column widths of the verdict table, in pixels: together they fit a 1600-pixel window.
WIDTHS = {"Time": 160, "Alert": 230, "Environment": 105, "Verdict": 170, "Suspect": 115, "Version": 120, "Score": 65,
          "Onset": 175, "Onset from": 130, "Service map from": 140, "Took": 75}
BY_SERVICE_LEVEL = " by (exported_service, level)"

panels = [
    row("Last hour", 0),
    panel("stat", "New error patterns", t(increase("log_templates_new_total", f'{ENV}, level="error"', "1h")),
          0, 1, 6, 4, description="Error messages never seen before for their service, last hour.",
          empty="Nothing mined yet", decimals=0),
    panel("stat", "Spiking patterns", t(increase("log_templates_spiking_total", window="1h")),
          6, 1, 6, 4, description="Known error and warning messages at 5 times their rate on the earlier release, or "
          "more, last hour.", empty="Nothing mined yet", decimals=0),
    panel("stat", "Lines mined", t(increase("log_templates_mined_lines_total", window="1h")),
          12, 1, 6, 4, "short", "Log lines grouped into patterns, last hour.", "Nothing mined yet", decimals=0),
    panel("stat", "Since the last miner cycle", t(f"time() - (max({LAST_SUCCESS}) > 0)"),
          18, 1, 6, 4, "s", "Time since the miner last finished a cycle; it runs every 5 minutes. One miner serves "
          "every environment, so this does not follow the picker.", "No complete cycle yet", decimals=0,
          thresholds=FRESHNESS),
    row("New error patterns by release", 5),
    per_cycle("New error patterns by release",
              t(increase("log_templates_new_total", f'{ENV}, level="error"', by=" by (exported_service)"),
                "{{exported_service}}"),
              0, 6, 24, 9, "Error messages never seen before for their service, with deploys marked: a bar just after "
              "a mark is a message that release brought. Hover the mark for the service and version.", NOTHING_MINED),
    row("Patterns and lines by service", 15),
    per_cycle("New patterns, by service and level",
              t(increase("log_templates_new_total", by=BY_SERVICE_LEVEL), "{{exported_service}} {{level}}"),
              0, 16, 12, 8, "Every level. The first cycles after the miner starts on an empty state find many: "
              "everything is new once.", NOTHING_MINED),
    per_cycle("Spiking patterns, by service and level",
              t(increase("log_templates_spiking_total", by=BY_SERVICE_LEVEL), "{{exported_service}} {{level}}"),
              12, 16, 12, 8, "Known error and warning messages at 5 times their rate on the earlier release, or more.",
              NOTHING_MINED),
    per_cycle("Lines mined, by service",
              t(increase("log_templates_mined_lines_total", by=" by (exported_service)"), "{{exported_service}}"),
              0, 24, 12, 8, "Lines read from Loki in each 5-minute cycle. A service that stops here has stopped "
              "logging, or the miner has stopped reading it.", NOTHING_MINED),
    panel("timeseries", "Time since the last miner cycle",
          t(f"time() - (max({LAST_SUCCESS}) > 0)", "since last cycle"), 12, 24, 12, 8, "s",
          "Climbs to about 5 minutes and drops, over and over, while the miner works. A line that keeps climbing is a "
          "miner that fails every cycle; a gap is a correlator that is down.", "No complete cycle yet", min=0,
          thresholds=FRESHNESS, custom={"thresholdsStyle": {"mode": "dashed"}}),
    row("Correlation verdicts, every environment", 32),
    json_table(
        panel("table", "Correlation verdicts", logs(VERDICTS), 0, 33, 24, 8, description="What the correlator said "
              "about each alert: the change that most likely caused it, or that none did. Every environment, whatever "
              "the picker says. Newest first.", empty=NO_VERDICTS, overrides=[
                  *(column(name, custom__width=width) for name, width in WIDTHS.items()),
                  # A verdict that blames nothing has no suspect: a dash, not the empty panel's message.
                  *(column(name, noValue="-") for name in ("Suspect", "Version", "Score")),
                  column("Verdict", custom__cellOptions={"type": "color-text"}, mappings=[{"type": "value", "options": {
                      "correlated": {"color": "orange", "index": 0},
                      "no_correlated_change": {"color": "blue", "index": 1},
                      "degraded": {"color": "red", "index": 2}}}]),
                  column("Score", decimals=2),
                  column("Took", unit="ms"),
              ]),
        {"Time": "Time", "alert_name": "Alert", "env": "Environment", "verdict": "Verdict",
         "top_suspect_service": "Suspect", "top_suspect_version": "Version", "top_score": "Score",
         "onset_at": "Onset", "onset_source": "Onset from", "topology_source": "Service map from",
         "latency_ms": "Took"}),
    json_table(
        panel("table", "Deploys", logs(DEPLOYS), 0, 41, 8, 8, description="Every deploy and config sync Argo CD "
              "reported, every environment, newest first.", empty="No deploys in this time range", overrides=[
                  column("Time", custom__width=160), column("Service", custom__width=110),
                  column("Version", custom__width=120)]),
        {"Time": "Time", "service": "Service", "version": "Version", "env": "Environment"}),
    per_cycle("Verdicts", t(increase("change_correlations_total", by=" by (verdict)"), "{{verdict}}"),
              8, 41, 8, 8, "Alerts judged for the chosen environment. The first verdict of a kind after the correlator "
              "starts can be missing here; the table has them all.", NO_VERDICTS),
    panel("timeseries", "Time to a verdict",
          [*t("histogram_quantile(0.95, sum by (le) (rate(change_correlation_duration_seconds_bucket"
              f"{{{ENV}}}[$__rate_interval])))", "p95"),
           *t("histogram_quantile(0.5, sum by (le) (rate(change_correlation_duration_seconds_bucket"
              f"{{{ENV}}}[$__rate_interval])))", "p50", "B")],
          16, 41, 8, 8, "s", "From the alert's arrival to its verdict, for the chosen environment. The objective is "
          "under 30 s (SC-001).", NO_VERDICTS, min=0, thresholds=steps(("green", None), ("red", 30)),
          custom={"drawStyle": "points", "pointSize": 8, "thresholdsStyle": {"mode": "dashed"}}),
]

dashboard = {
    "uid": "sv-log-patterns",
    "title": "Log patterns and correlation",
    "description": "New and spiking log messages after each deploy, and which change the correlator blames for an "
                   "alert (Project 2, T217).",
    "tags": ["sorted-vintage", "logs", "correlator"],
    "timezone": "utc",
    "schemaVersion": 39,
    "version": 1,
    "editable": False,
    "refresh": "30s",
    "time": {"from": "now-6h", "to": "now"},
    # The checkout dashboard's picker: BFF metrics exist in both environments before the miner has any.
    # Not a fixed list ("custom"): with one, Grafana 13.3 never asks for the deploy annotations.
    "templating": {"list": [{
        "name": "namespace", "label": "Environment", "type": "query", "datasource": PROM,
        "query": {"query": ENVIRONMENTS, "refId": "ns"}, "definition": ENVIRONMENTS,
        "current": {"text": "sv-dev", "value": "sv-dev"}, "refresh": 1, "sort": 1,
    }]},
    "annotations": {"list": [
        {"builtIn": 1, "datasource": GRAFANA, "enable": True, "hide": True,
         "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"},
        {"datasource": GRAFANA, "enable": True, "iconColor": "orange",
         "name": "Deploys", "target": {"type": "tags", "tags": ["deploy", "env:$namespace"], "matchAny": False,
                                       "limit": 100}},
    ]},
    "links": [
        {"title": "Checkout path", "type": "link", "url": "/d/sv-checkout", "keepTime": True, "includeVars": True},
        {"title": "RED: correlator", "type": "link", "url": "/d/sv-red-correlator", "keepTime": True},
    ],
    "panels": panels,
}

if __name__ == "__main__":
    print(json.dumps(dashboard, indent=2))
