"""
Convert the load generator's outcome CSVs (scripts/load_generator.py --output)
into the format ev_metrics.ipynb reads.

Input columns (written by load_generator.py):
    run_id, method, scenario, request_time, home_city, served_city,
    port_id, status, reject_reason, during_fault

Output, in ev_metrics/real_data/:
    outcomes.csv   one row per request, in the notebook's format
    ports.csv      port_id, initial_city for all 622 ports (the seeded split)

What the converter fills in:
    request_id     numbered per run (the load generator does not keep one)
    slot_start     = request_time. The server books every request from "now"
    slot_end       = request_time + 60 min (server default duration_min=60;
                     the load generator's start_time/end_time are not used by
                     the server, see app/main.py ReserveRequest)
    path           local / borrowed / redirected / rejected
    cities         city1 -> 1, city2 -> 2, city3 -> 3

Labels: the scenario runner calls the load generator without --method,
--scenario or --output, so files may say method "unknown" and scenario
"normal". Name each file <method>_<scenario>.csv (for example
static_crash.csv) and the converter takes the labels from the name, or pass
--method / --scenario when converting a single file.

Usage (from the project root):
    python ev_metrics/convert_outcomes.py results/static_normal.csv results/dynamic_normal.csv ...
    python ev_metrics/convert_outcomes.py "results/*.csv"
"""

import argparse
import glob
import os
import re
import sys

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

CITY_PORTS = {1: 310, 2: 200, 3: 112}   # scripts/seed_data.py CITIES
REAL_CITY = 1                            # real Caltech ACN stations are seeded in city1
N_REAL = 55                              # scripts/seed_data.py EXPECTED_STATIONS
METHODS = {"static", "dynamic"}
SCENARIOS = {"normal", "crash", "partition", "transfer_crash"}
REQUIRED_IN = ["request_time", "home_city", "served_city", "port_id", "status"]


def city_num(v):
    """'city2' -> 2, '2' -> 2, '' -> None"""
    if pd.isna(v) or str(v).strip() == "":
        return None
    m = re.search(r"(\d+)", str(v))
    return int(m.group(1)) if m else None


def labels_from_name(path):
    name = os.path.splitext(os.path.basename(path))[0].lower()
    parts = re.split(r"[_\-\s]+", name)
    method = next((p for p in parts if p in METHODS), None)
    scenario = next((p for p in parts if p in SCENARIOS), None)
    if "transfer" in parts and "crash" in parts:
        scenario = "transfer_crash"
    return method, scenario


def seeded_ports(seen_ids):
    """
    The seeded split: synthetic ports follow scripts/seed_data.py synthetic_plan,
    real ACN stations are read from the same data files seed_data.py uses. If those
    files are not on this machine, real station ids seen in the outcomes are used and
    the rest are placeholders, so the per-city counts (310/200/112) stay right.
    """
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    real_ids = None
    per_lot = 10
    try:
        m = re.search(r"PORTS_PER_SYNTHETIC_LOT\s*=\s*(\d+)",
                      open(os.path.join(ROOT, "scripts", "seed_data.py")).read())
        per_lot = int(m.group(1)) if m else per_lot
    except OSError:
        pass
    try:
        import seed_data  # noqa: E402  (needs psycopg; only used for the real station ids)
        cwd = os.getcwd()
        try:
            os.chdir(ROOT)
            _, real_ids = seed_data.load_real_stations()
        except BaseException:
            real_ids = None
        finally:
            os.chdir(cwd)
    except Exception:
        pass

    rows = []
    n_real = N_REAL if real_ids is None else len(real_ids)
    for city, total in CITY_PORTS.items():
        n_syn = total - (n_real if city == REAL_CITY else 0)
        for i in range(n_syn):
            pid = f"syn-c{city}-{i // per_lot + 1:02d}-p{i % per_lot + 1:02d}"
            rows.append((pid, city))
    if real_ids is None:
        real_ids = sorted({p for p in seen_ids if p and not str(p).startswith("syn-")})
        real_ids = real_ids[:N_REAL] + [f"acn-real-{k:02d}" for k in range(N_REAL - len(real_ids[:N_REAL]))]
    rows += [(pid, REAL_CITY) for pid in real_ids]
    ports = pd.DataFrame(rows, columns=["port_id", "initial_city"])
    # any synthetic id seen in the logs but not generated above (different lot size)
    extra = [p for p in seen_ids if p and p not in set(ports["port_id"]) and str(p).startswith("syn-")]
    if extra:
        print(f"note: {len(extra)} port ids in the logs are not in the seeded list, e.g. {extra[:3]}")
    return ports


def initial_city_of(pid, owner):
    if pid in owner:
        return owner[pid]
    m = re.match(r"syn-c(\d)-", str(pid))
    return int(m.group(1)) if m else REAL_CITY


def convert_file(path, method=None, scenario=None, slot_min=60):
    df = pd.read_csv(path)
    missing = [c for c in REQUIRED_IN if c not in df.columns]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")

    f_method, f_scenario = labels_from_name(path)
    m = method or f_method
    s = scenario or f_scenario
    if m:
        df["method"] = m
    if s:
        df["scenario"] = s
    for col in ("method", "scenario"):
        if col not in df.columns:
            df[col] = "unknown"
        df[col] = df[col].fillna("unknown").astype(str).str.strip().str.lower()
    if (df["method"] == "unknown").any():
        print(f"warning: {os.path.basename(path)} has method 'unknown'. "
              "Name the file <method>_<scenario>.csv or pass --method.")

    t = pd.to_datetime(df["request_time"], utc=True, format="mixed").dt.tz_convert(None)
    df["request_time"] = t
    df["slot_start"] = t
    df["slot_end"] = t + pd.Timedelta(minutes=slot_min)
    df["home_city"] = df["home_city"].map(city_num)
    df["served_city"] = df["served_city"].map(city_num)
    df["outcome"] = df["status"].astype(str).str.strip().str.lower()
    df["reject_reason"] = df.get("reject_reason", pd.Series(index=df.index, dtype=object)).fillna("")
    df.loc[df["outcome"] == "accepted", "reject_reason"] = ""
    df.loc[df["outcome"] != "accepted", ["served_city", "port_id"]] = None
    if "during_fault" in df.columns:
        df["during_fault"] = df["during_fault"].astype(str).str.lower().isin(["true", "1", "yes"]).astype(int)
    else:
        df["during_fault"] = 0
    if df["scenario"].iloc[0] != "normal" and df["during_fault"].sum() == 0:
        # the failure injector runs before the load generator and the whole run is
        # sent against the failed setup, so every request in a fault run counts
        df["during_fault"] = 1
        print(f"note: {os.path.basename(path)} is a {df['scenario'].iloc[0]} run with no during_fault flags; "
              "counting all its requests as during the fault")
    df["run_id"] = df["method"] + "-" + df["scenario"]
    df = df.sort_values("request_time").reset_index(drop=True)
    df["request_id"] = [f"R{i + 1:06d}" for i in range(len(df))]
    return df


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="outcome CSVs from load_generator.py (globs allowed)")
    ap.add_argument("--method", choices=sorted(METHODS), help="label for a single file")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), help="label for a single file")
    ap.add_argument("--slot-min", type=int, default=60, help="reservation length the server used (default 60)")
    ap.add_argument("--out", default=os.path.join(HERE, "real_data"))
    a = ap.parse_args()

    paths = sorted({p for f in a.files for p in (glob.glob(f) or [f])})
    if len(paths) > 1 and (a.method or a.scenario):
        ap.error("--method / --scenario only work with one file; name the files <method>_<scenario>.csv instead")
    frames = [convert_file(p, a.method, a.scenario, a.slot_min) for p in paths]
    df = pd.concat(frames, ignore_index=True)

    labels = pd.Series([f["run_id"].iloc[0] for f in frames if len(f)])
    multi = sorted(labels[labels.duplicated()].unique())
    if multi:
        print(f"warning: several files share a run label {multi}; they are combined into one run")

    ports = seeded_ports(set(df["port_id"].dropna().astype(str)))
    owner = dict(zip(ports["port_id"], ports["initial_city"]))
    acc = df["outcome"] == "accepted"
    port_city = df["port_id"].map(lambda p: initial_city_of(p, owner) if pd.notna(p) else None)
    df["path"] = "rejected"
    df.loc[acc & (df["served_city"] != df["home_city"]), "path"] = "redirected"
    df.loc[acc & (df["served_city"] == df["home_city"]), "path"] = "local"
    df.loc[acc & (df["served_city"] == df["home_city"]) & (port_city != df["home_city"]), "path"] = "borrowed"
    df["synthetic"] = 0

    cols = ["run_id", "method", "scenario", "request_id", "request_time", "home_city", "slot_start",
            "slot_end", "outcome", "served_city", "port_id", "path", "reject_reason"]
    cols += ["during_fault", "synthetic"]
    os.makedirs(a.out, exist_ok=True)
    df[cols].to_csv(os.path.join(a.out, "outcomes.csv"), index=False)
    ports.to_csv(os.path.join(a.out, "ports.csv"), index=False)

    print(f"wrote {os.path.join(a.out, 'outcomes.csv')} ({len(df)} requests) and ports.csv ({len(ports)} ports)")
    print(df.groupby(["method", "scenario"]).agg(requests=("outcome", "size"),
                                                accepted=("outcome", lambda x: (x == "accepted").sum()))
            .to_string())


if __name__ == "__main__":
    main()
