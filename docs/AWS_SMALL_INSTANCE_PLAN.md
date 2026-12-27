# TrustMemory low-cost AWS deployment approval plan

Status: prepared for review, not deployed. No CloudFormation stack, budget, IAM
role, EC2 instance, key pair or other AWS resource was created during preparation.
This document supersedes the older t3.medium recommendation and IAM defaults in
the companion Word guide. Preserve that guide's acceptance and backup checks.

## Proposed infrastructure

| Setting | Proposed value |
|---|---|
| Region | ap-south-1 (Mumbai) |
| Compute | One on-demand Ubuntu 24.04 x86_64 t3.small, 2 vCPU / 2 GiB RAM |
| CPU credit mode | Standard; no unlimited surplus-credit charges; sustained CPU can throttle |
| Storage | 30 GiB single-AZ encrypted gp3, baseline IOPS/throughput |
| Public network | One dynamic public IPv4; `trustmemory.duckdns.org` refreshes at deploy, boot and every 15 minutes |
| Firewall | TCP 80/443 and UDP 443 public; TCP 22 only the operator's IPv4 /32 |
| Backend | One container and Uvicorn worker; port 8000 private to Docker |
| Runtime memory ceilings | Backend 1,024 MiB; Caddy 256 MiB; 768 MiB nominal remainder for host/daemon |
| Build | Backend then web, parallel build disabled; Node heap capped at 768 MiB |
| Swap | 2 GiB private persistent swapfile, enabled by bootstrap |
| History | Last 100 in-memory runs; SQLite lessons/evidence/lineage persist independently |
| AWS permissions | No EC2 IAM role/profile by default; EnableSystemsManager=false |
| Inference | Remote Groq only; no GPU, local model or neural embedding model |
| Budget | Separate monitoring-only project-wide $25 monthly gross-spend budget |

No NAT Gateway, load balancer, RDS, Redis, S3 bucket, Route53 hosted zone, paid
CloudWatch log pipeline, custom KMS key or Reserved Instance commitment is added.
The application does not call AWS APIs, so it needs no instance permissions.
SSM administration remains optional behind EnableSystemsManager=true and needs
separate approval. That option grants only AmazonSSMManagedInstanceCore to an EC2
service role. CloudFormation still reports CAPABILITY_IAM because the optional
resources exist in the template; with the default false condition they are absent.

## Cost and credits

Prices queried through AWS's Price List API on 2026-12-27, Linux/shared tenancy,
730 hours per month. See deploy/aws/cost-estimate.json and estimate_cost.py for
SKUs and deterministic calculations. Gross costs are shown before credits.

| Item | Rate | Monthly USD |
|---|---|---:|
| EC2 t3.small | $0.0224/hour | 16.35 |
| 30 GiB gp3, single AZ | $0.0912/GB-month | 2.74 |
| One in-use public IPv4 | $0.005/hour | 3.65 |
| Monitoring-only budget email alerts | No actions or reports | 0.00 |
| **Total** | | **22.74** |

The same storage/IP with t3.medium is $39.09/month. The smaller configuration
saves approximately $16.35/month. A 31-day month (744 hours) is about $23.12.
No net-free assumption is made for IPv4 or EBS allowances.

AWS read-only API checks on 2026-12-27 confirmed t3.small FreeTierEligible=true,
plan FREE / ACTIVE, USD 100 remaining credits, and plan expiration 2027-06-27.
No account identifiers or credentials are recorded here. Credit state can change.
$100 covers approximately 4.40 730-hour months at this base estimate, assuming
all charges qualify and there is no other usage. It will not cover continuous
hosting for the entire six-month plan at this configuration.

Taxes, excess outbound traffic, additional disk IOPS/throughput, snapshots,
additional resources and Groq usage are excluded. Internet outbound transfer has
a shared 100 GB/month allowance across eligible AWS services/regions; do not
assume the whole allowance is available to this app if other workloads use it.
Groq limits and billing are independent of AWS credits. DuckDNS and Let's Encrypt
have no planned AWS charge. Local Docker logs and local SQLite backups consume
the existing disk; off-server backup transport/storage must be reviewed separately.

Free Plan does not mean unlimited free EC2 hours. Eligible usage consumes credits;
the plan expires on the date above or when credits are exhausted, whichever comes
first. Do not upgrade to Paid Plan or activate paid features automatically.
Plan suspension/expiry can make the demo unavailable. Maintain an off-server
backup before exhaustion. Stopped EC2 saves compute but retained EBS continues
to consume credits. The template deliberately retains the instance and disk on
stack deletion: stack deletion alone is not a reliable billing-stop procedure.

Sources: [EC2 Free Tier](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-free-tier-usage.html),
[plan billing](https://docs.aws.amazon.com/accounts/latest/reference/view-billing-information.html),
[EBS pricing](https://aws.amazon.com/ebs/pricing/),
[IPv4 pricing](https://aws.amazon.com/vpc/pricing/),
[outbound transfer](https://aws.amazon.com/ec2/pricing/on-demand/),
[Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/).

## Budget setup prepared for approval

deploy/aws/budget.yaml is a separate stack containing only AWS::Budgets::Budget.
It monitors the whole project's monthly gross costs, without tag-activation delays.
Credits/refunds are excluded; taxes/support/subscriptions are included. It emails
the owner-confirmed AlertEmail at actual spend greater than $5, $15, $20 and $25,
and forecast spend greater than $25. No SNS, Lambda, IAM actions or paid budget
reports are added. The address is a NoEcho parameter and must not be committed.

After explicit approval, create the budget first, verify the installed thresholds
and subscriber address through the read APIs, confirm email delivery/subscription
as applicable, then create compute. Initial forecast alerts may lack sufficient
history. Budget data and alerts can be delayed, so the budget is not a hard cap.
Check remaining credits regularly and arrange shutdown before they run out.
If AWS Settings offers a project spend limit, review its Free Plan availability
with the owner; do not upgrade the project to obtain it.

## Server-side secrets

The public hostname is **`trustmemory.duckdns.org`**. Its present DuckDNS IP is
expected to be different before EC2 launch. On the approved EC2 host, set
`DOMAIN=trustmemory.duckdns.org`, `DUCKDNS_SUBDOMAIN=trustmemory`, and
`CORS_ORIGINS=https://trustmemory.duckdns.org` (already in the example). Enter
the DuckDNS token only into the private server environment file. `deploy.sh`
updates DuckDNS over HTTPS from EC2, rejects a `KO` reply, and waits up to two
minutes for the hostname to resolve to the detected public IPv4 before it starts
Caddy. Bootstrap installs boot and 15-minute refreshes, including when the env
file is created after bootstrap. A changed IP can still cause a short outage until
DNS caches refresh. An Elastic IP would reduce that risk but is not in this cost
plan. The updater never puts the token on a command line or in its logs.

Caddy requests and renews a public certificate and redirects HTTP to HTTPS.
TCP 80/443 and UDP 443 are allowed by the security group and host firewall.
After launch, `verify.sh` checks the HTTPS health endpoint, redirect, certificate,
and application routes. Live certificate issuance and DNS propagation cannot be
established before the EC2 server exists. Do not run the updater locally: it
would point DuckDNS to the laptop's public IP.

The canonical secret file is /srv/trustmemory/env/.env.production, outside Git
and Docker image build context. Its parent has mode 0700 and the file 0600/0400.
Only backend receives LLM_API_KEY; there is no VITE secret. Compose reads this
file as data; deploy/rollback never source it as shell code. Single-quote JSON and
special-character values, for example:

```dotenv
MEMORY_API_KEYS='[{"principal":"curator_ops","roles":["curator","conflict_reviewer","verifier","auditor"],"token_sha256":"<64 lowercase hex characters>"}]'
```

Generate random application tokens privately and store only their SHA-256 digests
in this configuration. The raw Groq key must remain available to the backend;
hashing it would prevent authentication to Groq. It is protected by file permissions,
encrypted EBS and restricted SSH access. Docker/root operators can access container
secrets; only trusted operators should have that access. Never paste production
`docker compose config`, environment dumps or keys into logs/chat. The local
configuration tests use synthetic values exclusively.

## Suitability and remaining acceptance gate

t3.small preserves the application and its four actions, three modes, memory,
verification and UI. It trades capacity, build/update speed and retained transient
run history for cost. It is a candidate for a low-traffic hackathon deployment,
not a proven production capacity claim. A micro instance has too little headroom.
ARM requires a different AMI plus image/compatibility validation and is not part
of this release. Heavy benchmarks should run one at a time during a maintenance
window; rebuilds also need a maintenance window on the small host.

Local checks can validate code/configuration but cannot establish EC2 OOM,
CPU-credit behavior, actual TLS issuance or email alert delivery. After a separately
approved launch, accept this profile only after all four actions/three modes,
real Groq inference, two overlapping small requests, container memory/OOM events,
restart persistence and backup/restore-to-disposable-location checks pass. Do not
silently move to t3.medium or disable functionality to fix a capacity failure.

Before creating resources the owner must approve this exact plan and provide a
real budget-alert email address (the placeholder `[email address]` is not usable),
the private DuckDNS token through the server setup, and the private Groq key.
The hostname is already confirmed. PR #4 must receive review before selecting
its final full commit SHA. The public repository supports anonymous HTTPS clone;
no GitHub deploy key or access token is needed. Clone, check out that exact SHA,
and pass it to deploy.sh. The script rejects branch names, missing SHAs, and
checkout mismatches. A new commit after review needs re-review before it can be
the approved deployment SHA. Do not deploy the present PR head solely because it
is the latest branch version. Merge is a separate operation and is not yet
authorized. No
creation, IAM mutation, plan upgrade or deployment is authorized by this document.
