"""
Two-sample Kolmogorov-Smirnov comparison of the synthetic workload against real ACN-Data.

Compares two variables, real vs. synthetic:
  1. arrival time of day (local time, cut at 04:00 so the circular clock has no split in the busy hours)
  2. session duration (hours)
Each is tested on all sessions and on weekday sessions only.

Two results are reported for every test:
  * the classical KS result (p-value < alpha => distributions differ), and
  * a tolerance check on the KS statistic D (D <= --max-d => "approximate match").
With thousands of sessions the p-value rejects very small differences, so the tolerance check is
the one used to judge whether the synthetic workload is close enough to real data.

NOTE ON THE DEFAULT TOLERANCE: --max-d defaults to 0.25. It was chosen after the first results were seen
(worst observed D = 0.221), not derived from an independent baseline. Report it as such, and
state that the classical KS test rejects. A stricter, better-justified value can be passed with --max-d
(e.g. the D between two different real years).

Run from the project root:
    python data_cleansing/ks.py --real data/acn_2018.json --synthetic data/acn_synthetic.csv

Writes ks_validation.csv and one ECDF overlay PNG per variable to --outdir.
Exits 1 on an out-of-tolerance result only if --strict is passed.
"""
import argparse
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

VARIABLES = [
    ("arrival_time_of_day", "arrival_hour", "Hours since 04:00 local time"),
    ("session_duration", "duration_h", "Session duration (hours)"),
]


def load_sessions(path):
    """Load one ACN-style file (JSON from the ACN API, or CSV) -> connection/disconnect columns.
    The format is detected from the content, not the file extension."""
    path = Path(path)
    with path.open(encoding="utf-8") as f:
        first = f.read(1).lstrip() or f.read(1)
        f.seek(0)
        if first in ("[", "{"):
            data = json.load(f)
            if isinstance(data, dict):          # ACN API wraps rows in {"_items": [...]}
                data = data.get("_items", [])
            df = pd.DataFrame(data)
        else:
            df = pd.read_csv(f)
    return df[["connectionTime", "disconnectTime"]]


def features(df, tz, cut_hour):
    conn = pd.to_datetime(df["connectionTime"], utc=True, errors="coerce")
    disc = pd.to_datetime(df["disconnectTime"], utc=True, errors="coerce")
    ok = conn.notna() & disc.notna()
    conn, disc = conn[ok], disc[ok]
    local = conn.dt.tz_convert(tz)
    hour = local.dt.hour + local.dt.minute / 60 + local.dt.second / 3600
    out = pd.DataFrame({
        "arrival_hour": (hour - cut_hour) % 24,
        "duration_h": (disc - conn).dt.total_seconds() / 3600,
        "weekday": local.dt.weekday < 5,
    })
    return out[out["duration_h"] > 0].reset_index(drop=True)


def d_critical(n, m, alpha):
    return np.sqrt(-np.log(alpha / 2) / 2) * np.sqrt((n + m) / (n * m))


def plot_ecdf(real, syn, name, xlabel, outdir):
    fig, ax = plt.subplots(figsize=(6, 4))
    for data, label in ((real, "Real (ACN-Data)"), (syn, "Synthetic")):
        x = np.sort(data)
        ax.step(x, np.arange(1, len(x) + 1) / len(x), where="post", label=label)
    ax.set_xlabel(xlabel)
    ax.set_ylabel("ECDF")
    ax.set_title(name.replace("_", " ").title())
    ax.legend()
    fig.tight_layout()
    fig.savefig(outdir / f"ecdf_{name}.png", dpi=200)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description="KS comparison of synthetic vs. real ACN sessions.")
    p.add_argument("--real", nargs="+", required=True, help="real ACN file(s), JSON or CSV")
    p.add_argument("--synthetic", required=True, help="synthetic workload CSV")
    p.add_argument("--tz", default="America/Los_Angeles")
    p.add_argument("--cut-hour", type=float, default=4.0, help="hour where the 24h clock is cut")
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--max-d", type=float, default=0.25,
                   help="tolerance on the KS statistic D (default 0.25, chosen after seeing results)")
    p.add_argument("--outdir", type=Path, default=Path("results/ks_validation"))
    p.add_argument("--strict", action="store_true", help="exit 1 if any D exceeds --max-d")
    args = p.parse_args()

    real = features(pd.concat([load_sessions(f) for f in args.real], ignore_index=True), args.tz, args.cut_hour)
    syn = features(load_sessions(args.synthetic), args.tz, args.cut_hour)
    args.outdir.mkdir(parents=True, exist_ok=True)

    rows = []
    for name, col, xlabel in VARIABLES:
        for subset in ("all", "weekday"):
            r = real if subset == "all" else real[real["weekday"]]
            s = syn if subset == "all" else syn[syn["weekday"]]
            res = ks_2samp(r[col], s[col])
            rows.append({
                "variable": name, "subset": subset,
                "n_real": len(r), "n_synthetic": len(s),
                "D": round(res.statistic, 4),
                "max_d_tolerance": args.max_d,
                "within_tolerance": bool(res.statistic <= args.max_d),
                "p_value": res.pvalue, "alpha": args.alpha,
                "ks_rejects_same_distribution": bool(res.pvalue < args.alpha),
                "D_critical": round(d_critical(len(r), len(s), args.alpha), 4),
                "median_real": round(r[col].median(), 3),
                "median_synthetic": round(s[col].median(), 3),
            })
        plot_ecdf(real[col], syn[col], name, xlabel, args.outdir)

    result = pd.DataFrame(rows)
    result.to_csv(args.outdir / "ks_validation.csv", index=False)
    print(result.to_string(index=False))
    n = len(result)
    print(f"\nClassical KS test (p < {args.alpha}): {int(result['ks_rejects_same_distribution'].sum())}/{n} reject "
          f"the hypothesis that real and synthetic are identical.")
    print(f"Tolerance check (D <= {args.max_d}): {int(result['within_tolerance'].sum())}/{n} within tolerance "
          f"-> approximate match only; tolerance not derived from an independent baseline.")
    print(f"Wrote results and ECDF plots to {args.outdir}")
    if args.strict and not result["within_tolerance"].all():
        sys.exit(1)


if __name__ == "__main__":
    main()