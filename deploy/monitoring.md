# Testing monitoring and load checks

The Testing availability and load workflow probes both HTTPS health routes and the six product entry pages every 15 minutes. Failed checks are visible in GitHub Actions. Configure repository workflow notifications for the people who should receive failures. Each run saves its measurements for 14 days.

Run the workflow manually with the `load` profile for 80 requests with a maximum of six in flight. The test makes read-only calls and does not call AI providers or change client records. The probe fails on unexpected responses, timeouts, or a p95 above five seconds. This is a testing smoke threshold. It does not establish capacity or a production service objective.

```bash
python deploy/testing_probe.py --base-url https://vr.shivankchahal.in --profile load --report testing-probe.json
```

The existing admin status endpoint, `GET /api/admin/status`, reports in-process request counts, server errors, limited responses, and latency histogram counts by fixed request group. The last bucket has no upper limit. Use deltas between samples for each worker and account for counter resets after restarts. The status payload exposes these counts only to administrators. Request logs supply route, request ID, tenant and product context for investigation. Keep access to those logs restricted.

When the external probe fails, review the affected routes and compare the error and latency counters with the deployment run and VM logs. Repeat the load profile after confirming the baseline monitor is healthy. Production alert delivery, distributed aggregation, and capacity targets need decisions for the production environment.

