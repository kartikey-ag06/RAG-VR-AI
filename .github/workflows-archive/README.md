# GitHub workflow inventory

Inventory from main when this archive was created. The pull-request CI workflow is a separate change.

| Workflow | Trigger | Purpose | Decision |
| --- | --- | --- | --- |
| deploy.yaml | Main push or manual | Build and deploy to the testing VM, smoke test, roll back unhealthy deploys | Keep |
| dependency-audit.yml | Dependency-related PR, weekly or manual | Audit Python and JavaScript dependencies | Keep |
| database-drill.yml | Database-related PR or main push, or manual | Exercise ephemeral PostgreSQL, RLS and restore | Keep |
| partner-sdk.yml | Relevant PR or main push | Compile and test TypeScript SDK contracts | Keep |
| testing-monitor.yml | Scheduled, manual, or probe-related main push | Testing availability and load measurements | Keep |
| testing-db-rls-cutover.yml | Push to codex/testing-db-rls-cutover | Restricted runtime and policy cutover on testing | Keep while the cutover remains paused |
| testing-db-role-diagnostic.yml | Push to codex/testing-db-role-diagnostic | Inspect runtime role privileges and policies | Keep for the pending cutover |
| testing-migration-unblock.yml | Push to codex/testing-migration-unblock | Stop obsolete one-off containers pinned to two old image SHAs | Archived after the release queue incident |
| testing-release-diagnostic.yml | Push to codex/testing-retention-smoke | Inspect containers, process state and disk during the retention rollout | Archived after that rollout diagnostic |
| testing-retention-inventory.yml | Push to codex/testing-retention-inventory | Inventory testing evidence storage without reading records | Archived after the inventory |
| testing-retention-smoke.yml | Push to codex/testing-retention-smoke | Verify expiry and holds against disposable synthetic data | Archived after the smoke test |

History for the archived files includes `c95b651` (migration unblock), `74e2c51` (release diagnostics), `47f17b7` (evidence inventory), and `ef67097` (retention smoke).

To restore an archived workflow, open a reviewed PR that uses `git mv .github/workflows-archive/<filename> .github/workflows/<filename>`. Check the target environment, branch trigger and any pinned image or container assumptions before running it. The archived retention smoke workflow changes only temporary synthetic data. Copying a file into the archive does not run it.
