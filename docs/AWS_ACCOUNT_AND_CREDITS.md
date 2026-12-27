# AWS Account, Credits & Cost Planning — TrustMemory

Read this before launching CloudFormation so there are no billing surprises.

## Recommended instance profile

| Setting | Value |
| --- | --- |
| Region | `ap-south-1` (Mumbai) |
| Instance type | `t3.medium` (2 vCPU, 4 GiB RAM, `standard` CPU credits) |
| OS | Ubuntu 24.04 LTS x86_64 |
| Storage | 30 GiB encrypted `gp3` EBS |
| Networking | 1 VPC, 1 public subnet, 1 IGW (NO NAT Gateway, NO ALB) |
| Database | Embedded SQLite + WAL on EBS (NO RDS, NO Redis) |
| LLM inference | Remote Groq API (NO GPU instance) |
| **Estimated cost** | **~$35–45/month before applicable taxes and extra egress traffic** |

*(Actual rates depend on AWS `ap-south-1` pricing at the time of launch; check the AWS Pricing Calculator for exact estimates.)*

## Account & credit options

| Option | What to check before launching |
| --- | --- |
| **New AWS Free Plan** | Can provide **$100** initial credits plus up to **$100** in eligible activity credits (valid up to 6 months or until credits are exhausted). Automatically suspends resources at expiry/exhaustion with a 90-day recovery period. Cannot be combined with other promo credits. |
| **Existing promotional / student credits** | Open **AWS Billing → Credits** and confirm remaining balance, expiration date, and whether EC2 (`t3.medium`) and EBS (`gp3`) are eligible services. |
| **AWS Educate** | Designed for hands-on learning labs; do **not** assume it grants a persistent production hosting credit balance. |
| **Paid Plan** | Continues running after credits expire — **will charge your payment method** once credits run out. Always configure AWS Budget alerts first. |

### Important `t3.medium` eligibility note

`t3.medium` is recommended for smooth Docker builds and runtime headroom alongside Caddy + FastAPI + SQLite, **but `t3.medium` is NOT a listed EC2 Free Tier-eligible instance type.**

- If your account has **active promotional or Free Plan credits** that cover general EC2 usage, `t3.medium` charges draw down those credits.
- If you have **no credits** and want minimum cost, you can select `t3.small` in the CloudFormation parameter dropdown (2 GiB RAM; relies on the 2 GiB swapfile configured by `bootstrap.sh` during Docker builds).
- Do **not** create duplicate AWS accounts or upgrade a Free Plan blindly without checking your actual credit terms in **Billing → Credits**.

## Mandatory billing guardrails

1. Enable **MFA** on root and any IAM admin user.
2. Open **Billing → Budgets** and set alerts at **$5**, **$20**, and **$45** monthly spend (plus forecasted spend > 100%).
3. Open **Billing → Billing Preferences** and enable **Receive Free Tier Usage Alerts** and **Receive PDF Invoices by Email**.
4. When the hackathon evaluation finishes, follow the cleanup steps in [AWS Friend Deployment Guide](AWS_FRIEND_DEPLOYMENT_GUIDE.md#safe-shutdown--stopping-aws-billing) — remember that EBS volumes continue billing until deleted even after an EC2 instance is stopped or terminated.

## Useful official links

- AWS Free Tier & account setup: <https://aws.amazon.com/free/>
- AWS Billing – Credits: <https://console.aws.amazon.com/billing/home#/credits>
- AWS EC2 Console: <https://console.aws.amazon.com/ec2/>
- AWS CloudFormation Console: <https://console.aws.amazon.com/cloudformation/>
- Groq API Keys: <https://console.groq.com/keys>
