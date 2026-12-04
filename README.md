# sorted-vintage-gitops

Desired state for the **Sorted Vintage** platform ([project overview and measured results](https://github.com/Rclaye/sorted-vintage-infra)). Argo CD syncs this repository to the cluster; nothing else writes workloads to it ([ADR-0002](https://github.com/Rclaye/sorted-vintage-infra/blob/main/docs/adr/0002-git-is-the-only-path-to-the-cluster.md)).

## Layout

```text
bootstrap/                     Argo CD root application (app of apps)
platform/<component>/          Shared add-ons: ingress, monitoring, logging, tracing, data stores
platform/observability/dashboards/  Grafana dashboards as code (the checkout path, with deploy markers and SLOs)
policies/                      Kyverno policies, enforced at admission and checked in CI
services/<name>/base/          Service manifests
services/<name>/overlays/dev   Synced automatically
services/<name>/overlays/prod  Changed only by reviewed pull request
```

## Who changes what

| Path | Changed by |
| --- | --- |
| `services/*/overlays/dev` image tags | GitHub Actions |
| `services/*/overlays/prod` | Promotion pull requests |
| Everything else | The engineer, by pull request |
