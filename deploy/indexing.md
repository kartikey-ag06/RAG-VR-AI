# PostgreSQL indexing and release verification

PostgreSQL documents with status `processing` are the durable queue. Upload stores the original before the document becomes eligible. Workers claim one pending row with `FOR UPDATE SKIP LOCKED`. They publish extracted text and the final status in the same transaction. A worker interruption leaves the row pending. A recoverable storage error defers that row for 30 seconds so other uploads can proceed. A document parsing error is shown on the document.

Each running instance checks for new work about every five seconds when idle and rebuilds its search snapshot when shared document metadata changes. Local-only deployments keep the existing manifest recovery path. Use shared object storage for rendered page images and figures across hosts. For local image storage, use a shared media volume if more than one instance must serve the rendered evidence.

## Recovery exercise

1. Use the disposable pgvector service in the database and restore workflow. The indexing regression simulates an interrupted claim, checks that a competing worker cannot claim the same document, checks retry backoff, then verifies searchable text on a second instance.
2. On testing, submit a synthetic text upload with a scoped key and wait for the document to become searchable. Record upload-to-search time and the image SHA. Test recovery with a disposable database and separate workers so a deliberate interruption does not disrupt shared testing.
3. Use the immutable image SHA, public health endpoints, and six product-page checks to verify a release. The database workflow runs its restore and policy checks only on its disposable service. Keep live deletion disabled and leave the testing role and RLS policies untouched during verification.

## Request telemetry

Slow and failed requests record the request ID, registered route, resolved tenant, resolved product where available, HTTP status and elapsed milliseconds. Set `VR_RAG_LOG_ALL_REQUESTS=1` with INFO logging for a bounded synthetic traffic exercise. Collect the logs from each instance in the deployment's log platform and group the latency and error results by route and product. Keep access to tenant-labelled logs restricted.

Record recovery time, throughput, and latency against agreed release targets. This workflow provides automated correctness evidence. Production promotion, distributed monitoring acceptance, and measured production recovery objectives require the production environment and agreed thresholds.

