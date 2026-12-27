# Small-instance preparation validation

Executed 2026-12-27 on the macOS ARM development machine against release main
170b101 plus the changes in fix/aws-cloudformation-release (PR #4). Rechecked
after configuring the confirmed DuckDNS hostname.
No AWS resources were created. All AWS calls during preparation were read-only
DescribeInstanceTypes, GetProducts, GetAccountPlanState and ValidateTemplate.

| Check | Result |
|---|---|
| Full backend suite, including deployment tests | 837 passed; 3 existing Pydantic serializer warnings; rerun after pinned-commit change |
| Focused deployment checks | 27 passed; previous safety checks plus matching DuckDNS settings, updater checks, full-SHA requirement and detached checkout |
| Frontend unit tests | 21 passed |
| TypeScript and production build | Passed |
| Production build with NODE_OPTIONS=--max-old-space-size=768 | Passed |
| CloudFormation local schemas, cfn-lint 1.64.0, ap-south-1 | Both infrastructure and budget templates passed |
| AWS ValidateTemplate, ap-south-1 | Both passed; optional IAM declared in infrastructure, none in budget |
| Docker Compose v5.8.1 local config | Passed with synthetic credentials; 1,024 MiB backend + 256 MiB web; no public backend port; literal JSON preserved; key absent from web environment |
| Local template safety assertions | Passed: encrypted retained gp3, IMDSv2, Standard CPU credits, IAM conditions disabled by default, SSH parameter, no unexpected services, gross-cost alerts |
| Shell syntax, all deploy/aws/*.sh | Passed bash -n |
| DuckDNS updater Python syntax | Passed py_compile |
| git diff --check | Passed |
| Reproducible cost script | $22.74 small / $39.09 medium for 730-hour month; public rates checked against AWS API |

Reproduce with a Python test environment containing the project's dev dependencies:

```bash
python -m pytest backend/tests -ra
node --test frontend/tests/experience/*.test.ts frontend/tests/memory/*.test.ts
NODE_OPTIONS=--max-old-space-size=768 npm --prefix frontend run build
cfn-lint -r ap-south-1 -t deploy/aws/cloudformation.yaml deploy/aws/budget.yaml
python deploy/aws/estimate_cost.py
```

Do not render Compose config with real credentials into public logs. The local
Compose checks used synthetic values and wrote only to a private temporary file.

## Limits of these checks

There is no running Docker daemon on this Mac. Container builds/startup with
actual cgroup limits and Ubuntu bootstrap were not executed. The frontend heap
test bounds Node managed heap only; it does not prove total process memory fits.
No t3.small exists yet, so host RAM pressure/OOM, swap performance, CPU-credit
throttling, EC2 concurrency, public TLS, production Groq inference, restart
persistence and actual budget email delivery remain target-host acceptance gates.
No fresh live-provider or browser journey is claimed by this configuration change.
DuckDNS calls in unit tests are mocked; the real DuckDNS token, EC2 public IP,
DNS propagation and public Caddy certificate require the approved target host.
The repository was confirmed PUBLIC through GitHub and anonymous HTTPS Git read
succeeded. PR #4 remains open without a submitted review. Deployment now demands
an exact full SHA, but deciding which SHA has been reviewed remains a human gate.

cfn-lint, explicit local security invariants and AWS ValidateTemplate are separate
checks; cfn-guard was not run. ValidateTemplate does not prove quotas, capacity,
parameter-specific IAM absence or deployment success. No CloudFormation change
set or stack was created. The default false IAM condition is inspected locally;
the resource plan must still be reviewed at the actual approval gate.

See [the final infrastructure and cost plan](AWS_SMALL_INSTANCE_PLAN.md). The
owner must approve resource creation and provide a hostname and alert email
before the budget or compute is created. Production secrets are entered privately.
