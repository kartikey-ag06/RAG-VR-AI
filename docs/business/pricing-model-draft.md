# Pricing model draft

| Option | Billing unit | Useful when | Price |
| --- | --- | --- | --- |
| Per device per month | Active provisioned device | A fleet is assigned to individual operators or shifts | TODO |
| Per site | Operating location | Multiple workers share a predictable workflow at one site | TODO |
| Per pack | Enabled sector pack per organisation | Clients roll out different workflows over time | TODO |

| Cost driver | What to measure in the pilot |
| --- | --- |
| AI chat and revisions | Provider requests and input/output tokens per cited answer and draft |
| Vision | Image requests, retries and image sizes per completed inspection |
| Speech transcription | Audio seconds sent to the server per request, plus retries |
| Storage | Document and page-image bytes, evidence bytes, retention duration and backup copies |
| Infrastructure | Compute, database reads/writes, outbound traffic and TURN relay usage where enabled |

TODO for the team to decide included volumes, overages, support and hardware terms after a pilot.
