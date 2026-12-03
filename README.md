## Local database setup (instructions generated via CLAUDE)

Each city runs its own single-node CockroachDB. The database files (`proj-city*/`) are not committed to git. Rebuild them from the files in this repo.

Requirements: Python venv with `requirements.txt` installed, and the `cockroach` binary available.

How to rebuild:
1. WSL Ubuntu, Python 3.10: python -m venv .venv && source .venv/bin/activate && python -m pip install -r requirements.txt. Put your ACN API key in .env as ACN_API_KEY (never commit this file)

2. Fetch data: python data_cleansing/get_data.py

3. Start the nodes, create the dbs & schema (run from the project root, safe to re-run):
   ```
   chmod +x scripts/start_cockroach.sh
   ./scripts/start_cockroach.sh
   ```
   This starts three single-node CockroachDBs in the background: city1 (SQL 26258, console 8081), city2 (26259, 8082), city3 (26260, 8083). It also creates each city's database and applies db/schema.sql.

4. Seed ports: python scripts/seed_data.py (run from the project root, safe to re-run)
   city1 gets 310 ports (55 real Caltech ACN stations + 255 synthetic), city2 gets 200 and city3 gets 112 (all synthetic). Synthetic lots and ports have ids starting with `syn-`.

 ## Running the reservation servers

Each city has its own FastAPI server (app/main.py) that talks only to its own database. The CITY env var picks which one. Start the three databases and seed the ports first (steps above).

5. Start one server per city, each in its own terminal (run from the project root):
   ```
   LENDING=off CITY=city1 uvicorn app.main:app --port 8001
   LENDING=off CITY=city2 uvicorn app.main:app --port 8002
   LENDING=off CITY=city3 uvicorn app.main:app --port 8003
   ```
   LENDING picks the method: `off` is static escrow (each city only books its own ports, a full city redirects once), `on` is dynamic escrow (a full city first borrows idle ports from a neighbor, then redirects if that fails). Use the same value on all three servers. Restart the servers after changing it.

6. Check a server: curl localhost:8001/health (should return the city, db "up" and its port count)

7. Make a reservation:
   ```
   curl -X POST localhost:8001/reserve -H "Content-Type: application/json" -d '{"u_id": 1}'
   ```
   Optional fields: arrive_in_min (0-10, default 0) and duration_min (default 60). Every attempt is logged in that city's `requests` table (home_city, handled_by, redirect_count, retries, status, reject_reason).

Settings (env vars, all optional): LENDING (off/on, default off), LEND_BATCH (ports per loan, default 5), MAX_REDIRECTS (default 1). Redirect order is set in NEIGHBORS in app/main.py: city1 -> city2, city2 -> city1, city3 -> city1.

Make sure to keep servers running for the workload generator.

## Load Testing and Failure Scenarios

### Load Generator
The load generator replays reservation requests from the generated ACN dataset against the city APIs using a compressed timeline. Requests are sent to the city servers based on their assigned city, and the results are recorded in an outcome CSV for analysis.

Generate a compatible workload CSV from the project root:
```bash
python3 scripts/workload_generator.py --count 100 --output data/acn_synthetic.csv
```
Preview generated requests:
```bash
python3 scripts/load_generator.py --csv data/acn_synthetic.csv --limit 5
```
To submit all generated requests, make sure your city API servers are still running:
```bash
python3 scripts/load_generator.py --csv data/acn_synthetic.csv --send
```

### Scenario Runner
The scenario runner executes predefined load-testing scenarios against the three city APIs. It coordinates the load generator and failure injector to test reservation behavior under different operating conditions.
With the city API servers running and a workload CSV generated as described above, run the scenario runner from the project root. Choose `static` or `dynamic` for `--method`:

```bash
python3 scripts/scenario_runner.py --method static --csv data/acn_synthetic.csv
```

### Running EV Metrics



The commands below generate a 100-session workload, collect normal-run outcomes for both methods, convert them, and prepare the metrics notebook. Run the database setup and port seeding steps above first.

Note: The goal here is to generate and save one outcome CSV per method/scenario. The APIs must be running, and their `LENDING` setting should match the method being tested (`off` for static, `on` for dynamic). Use a unique `--output` path for every run.

Generate the workload CSV:
```bash
python3 scripts/workload_generator.py --count 100 --output data/acn_synthetic.csv
```
Validate the synthetic workload against real ACN-Data (two-sample KS on arrival time of day and session duration). Compare the same workload CSV that will be sent to both methods:
```bash
python3 data_cleansing/ks.py \
  --real data/acn_2018.json --synthetic data/acn_synthetic.csv --max-d 0.30
```
Writes `results/ks_validation/ks_validation.csv` and ECDF plots.

Start the three API servers with static lending disabled, one command in each terminal:
```bash
LENDING=off CITY=city1 uvicorn app.main:app --port 8001
LENDING=off CITY=city2 uvicorn app.main:app --port 8002
LENDING=off CITY=city3 uvicorn app.main:app --port 8003
```

In another terminal, collect static-method outcomes:
```bash
python3 scripts/load_generator.py --csv data/acn_synthetic.csv --send \
  --method static --scenario normal --output results/static_normal.csv
```

Stop the three API servers with Ctrl+C. Restart them with dynamic lending enabled, one command in each terminal:
```bash
LENDING=on CITY=city1 uvicorn app.main:app --port 8001
LENDING=on CITY=city2 uvicorn app.main:app --port 8002
LENDING=on CITY=city3 uvicorn app.main:app --port 8003
```

In another terminal, collect dynamic-method outcomes:
```bash
python3 scripts/load_generator.py --csv data/acn_synthetic.csv --send \
  --method dynamic --scenario normal --output results/dynamic_normal.csv
```

Convert both outcome CSVs into the notebook's input format:
```bash
python3 ev_metrics/convert_outcomes.py \
  results/static_normal.csv results/dynamic_normal.csv \
  --out ev_metrics/real_data
```
The converter writes `outcomes.csv` and `ports.csv` to `ev_metrics/real_data`. Open `ev_metrics/ev_metrics.ipynb` in VS Code and select **Run All**; keep `USE_REAL_DATA = True`.

Use unique `--output` paths for additional runs so they don't overwrite prior outcomes. The scenario runner currently writes every run to the same default `results/outcomes.csv`, so use the load-generator commands above when collecting multiple files for ev-metrics.

### Reproducing the Phase 3 evaluation results

These are the exact runs behind the results in the report and slides. There are two experiments, each with four runs (static and dynamic, normal and City 2 crash):

| Experiment | Requests | Home cities | Results |
|---|---|---|---|
| 1, skewed demand | 3,000 | all in city1 (load generator before the multi-city update) | `old_3000/results/`, `old_3000/results_real/` |
| 2, distributed demand | 10,000 | 60% city1, 25% city2, 15% city3 | `results/`, `ev_metrics/results_real/` |

**Reset between every run.** Dynamic escrow moves ports between cities, and a borrowed port stays in the borrower's database after a run. Clearing only `reservations` and `requests` is not enough: the next run would start with ports already moved (our first dynamic crash run showed 622 instead of 422 because of this). Undo the lending in every city before each run:
```bash
reset_db() {
  for c in 1 2 3; do
    cockroach sql --insecure --host=localhost:$((26257 + c)) -d city$c -e "DELETE FROM reservations; DELETE FROM requests; DELETE FROM ports WHERE home_city <> 'city$c'; DELETE FROM lots WHERE city <> 'city$c'; UPDATE ports SET booking_city = home_city;"
  done
}
```

**Crash scenario.** Stop City 2's database before the run and pass `--during-fault`, then restart it afterwards:
```bash
pkill -f "store=proj-city2"; sleep 3
python3 scripts/load_generator.py --csv data/acn_synthetic.csv --send \
  --method static --scenario crash --during-fault --output results/static_crash.csv
./scripts/start_cockroach.sh
```
The servers keep running, so any booking, redirect or loan that needs City 2's database fails. (The failure injector's crash also wipes the store, which we did not want here, so we stopped the node directly.)

**Experiment 2 as one batch job (Sol).** `scripts/run_10k.sh` runs all four runs and the metrics in order: start the databases, reset, start the servers with `LENDING=off`, static normal, reset, crash City 2, static crash, restart City 2, reset, restart the servers with `LENDING=on`, dynamic normal, reset, crash City 2, dynamic crash, then convert and run the notebook. Running it as a batch job means a dropped browser connection does not stop it. From the project root, after generating the workload and seeding the ports:
```bash
python3 scripts/workload_generator.py --count 10000 --seed 42
sbatch scripts/run_10k.sh          # about 45 minutes; log in ev10k_<jobid>.log
tail -40 ev10k_<jobid>.log         # summary table and ALL DONE at the end
```
Edit the `PATH` line at the top of the script to point at your own Python environment and `cockroach` binary.

**Metrics.** Name each outcome file `<method>_<scenario>.csv` so the converter can read the labels from the file name, then:
```bash
python3 ev_metrics/convert_outcomes.py "results/*.csv"
jupyter nbconvert --to notebook --execute --inplace ev_metrics/ev_metrics.ipynb
cat ev_metrics/results_real/summary.txt
```
Notes on reading the numbers: the server books every request from the current time for 60 minutes, so ports fill within the first minutes of a run and later requests are rejected (low acceptance rates are expected). The notebook counts a crashed city's ports as free when computing SRR, so SRR in the crash runs is overstated; the report quotes SRR from the normal runs and explains the crash values.

### Failure Injector
The failure injector simulates failures in individual city servers during load testing.
Supported failure scenarios:
- **Crash:** Stops the selected city node, removes its local database store, and restarts the node to simulate a node failure and data loss.
- **Partition:** Simulates a network partition by preventing the selected city from communicating normally with the other city servers.
The failure injector is used by the scenario runner to evaluate reservation availability, fault tolerance, and system behavior during failures.

## Tests
Both tests delete all reservations and requests first, so only run them on test data.
- Double-booking test (no servers needed, only city3's database): `python -m scripts.test_concur`. It fires 400 simultaneous requests at city3's 112 ports for the same hour. Pass = 112 accepted, 0 double bookings.
- Lending test (all three servers running with LENDING=on): `python -m scripts.test_lending`. It fills city1, sends 200 simultaneous requests, and checks all three databases for double bookings. Pass = 0 double bookings.

After a test, clear leftover data before trying the API by hand:
```
cockroach sql --insecure --host=localhost:26258 -d city1 -e "DELETE FROM reservations; DELETE FROM requests; DELETE FROM ports WHERE home_city <> 'city1'; DELETE FROM lots WHERE city <> 'city1'"
```
(repeat on 26259/city2 and 26260/city3, and for those two use `UPDATE ports SET booking_city = home_city` in place of the two DELETEs on ports and lots)  
