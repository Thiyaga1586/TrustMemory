"""Reproduce public on-demand estimates; no credentials or AWS API calls.

Rates retrieved from AWS Price List API in ap-south-1 on 2026-12-27.
Price List SKUs: small QYQXSB5RHTECU8TP, medium 4NK2QE2HS7XC4TZC,
single-AZ gp3 D7RMW443YWTMZ4V5, IPv4 H6SHSM3KDNNZRM9E.
"""
import json
from decimal import Decimal as D


def estimate(instance="t3.small", hours=730, storage_gib=30):
    rates = {"t3.small": D("0.0224"), "t3.medium": D("0.0448")}
    compute = rates[instance] * hours
    storage = D("0.0912") * storage_gib
    ipv4 = D("0.005") * hours
    total = compute + storage + ipv4
    return {"instance": instance, "hours": hours, "storage_gib": storage_gib,
            "ec2_usd": str(compute.quantize(D(".01"))),
            "ebs_usd": str(storage.quantize(D(".01"))),
            "ipv4_usd": str(ipv4.quantize(D(".01"))),
            "total_usd": str(total.quantize(D(".01"))),
            "months_per_100_usd": str((D(100) / total).quantize(D(".01")))}


if __name__ == "__main__":
    print(json.dumps({"region": "ap-south-1", "pricing_checked_utc": "2026-12-27",
        "basis": "Public Linux on-demand rates before credits, tax, additional traffic, snapshots and Groq",
        "monthly": [estimate(), estimate("t3.medium")],
        "budget_usd": "25.00", "credit_balance_last_checked_usd": "100.00",
        "warning": "Estimate only; budget alerts are delayed and do not enforce a spending cap."}, indent=2))
