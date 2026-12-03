#!/bin/bash
#SBATCH --job-name=ev10k
#SBATCH -c 4
#SBATCH -t 03:00:00
#SBATCH -o ev10k_%j.log

# Runs all four 10k experiments plus the metrics as one batch job,
# so a dropped browser connection does not stop it.
# Submit from the project root:   sbatch scripts/run_10k.sh

set -x
cd "${SLURM_SUBMIT_DIR:-$(pwd)}"
export PATH=$HOME/.conda/envs/ev/bin:$HOME/bin:$PATH   # edit: your Python env and cockroach binary
hash -r
mkdir -p results logs

reset_db() {
  cockroach sql --insecure --host=localhost:26258 -d city1 -e "DELETE FROM reservations; DELETE FROM requests; DELETE FROM ports WHERE home_city <> 'city1'; DELETE FROM lots WHERE city <> 'city1'; UPDATE ports SET booking_city = home_city;"
  cockroach sql --insecure --host=localhost:26259 -d city2 -e "DELETE FROM reservations; DELETE FROM requests; DELETE FROM ports WHERE home_city <> 'city2'; DELETE FROM lots WHERE city <> 'city2'; UPDATE ports SET booking_city = home_city;"
  cockroach sql --insecure --host=localhost:26260 -d city3 -e "DELETE FROM reservations; DELETE FROM requests; DELETE FROM ports WHERE home_city <> 'city3'; DELETE FROM lots WHERE city <> 'city3'; UPDATE ports SET booking_city = home_city;"
}

start_servers() {   # $1 = off or on
  pkill -f "uvicorn app.main"; sleep 2
  for n in 1 2 3; do
    LENDING=$1 CITY=city$n nohup uvicorn app.main:app --port 800$n > logs/city$n.log 2>&1 &
  done
  sleep 8
  for n in 1 2 3; do curl -s localhost:800$n/health; echo; done
}

run() {   # $1 method, $2 scenario, $3 extra flag
  python scripts/load_generator.py --csv data/acn_synthetic.csv --send \
    --method $1 --scenario $2 $3 --output results/$1_$2.csv > logs/$1_$2.out 2>&1
  echo "done $1 $2:"; cut -d, -f8,9 results/$1_$2.csv | sort | uniq -c | sort -rn | head -4
}

./scripts/start_cockroach.sh
reset_db

# ---- static ----
start_servers off
run static normal
reset_db
pkill -f "store=proj-city2"; sleep 3
run static crash --during-fault
./scripts/start_cockroach.sh
reset_db

# ---- dynamic ----
start_servers on
run dynamic normal
reset_db
pkill -f "store=proj-city2"; sleep 3
run dynamic crash --during-fault
./scripts/start_cockroach.sh
reset_db

# ---- metrics ----
python ev_metrics/convert_outcomes.py "results/*.csv"
jupyter nbconvert --to notebook --execute --inplace ev_metrics/ev_metrics.ipynb
cat ev_metrics/results_real/summary.txt

# ---- shut down ----
pkill -f "uvicorn app.main"
pkill -f "cockroach start-single-node"
echo "ALL DONE"
