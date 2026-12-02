
"""
load_generator.py

Step 3: Reservation Request Format

Converts ACN workload CSV records into JSON payloads
compatible with Hrisika's reservation API schema.

Required CSV fields:
    _id
    sessionID
    spaceID
    siteID
    connectionTime
    disconnectTime
    timezone

Usage:
    python3 scripts/load_generator.py --csv PATH_TO_CSV

Optional API testing:
    python3 scripts/load_generator.py --csv PATH_TO_CSV --send
"""

import argparse
import hashlib
import json
from pathlib import Path
import pandas as pd
import csv
import uuid
from datetime import datetime, timezone


SITE_TO_CITY = {
    "0001": "city1",
    "0002": "city2",
    "0003": "city3"
}


SPACE_TO_PORT = {}

# API endpoints for the three city servers.
CITY_API_URLS = {
    "city1": "http://localhost:8001",
    "city2": "http://localhost:8002",
    "city3": "http://localhost:8003",
}

OUTCOME_COLUMNS = [
    "run_id",
    "method",
    "scenario",
    "request_time",
    "home_city",
    "served_city",
    "port_id",
    "status",
    "reject_reason",
    "during_fault",
]

REQUIRED_COLUMNS = [
    "_id",
    "sessionID",
    "spaceID",
    "siteID",
    "connectionTime",
    "disconnectTime",
    "timezone",
]


def generate_user_id(session_id):
    """
    Generates a deterministic integer user ID
    from the ACN session ID.

    The same session ID always produces the same user ID.
    """

    hashed = hashlib.sha256(
        str(session_id).encode("utf-8")
    ).hexdigest()

    return int(hashed[:8], 16)


def convert_timestamp(timestamp, timezone):
    """
    Converts an ACN timestamp into an ISO 8601 string.

    If the timestamp is timezone-naive, the timezone
    provided by the ACN dataset is applied.
    """

    if pd.isna(timestamp):
        raise ValueError("Missing timestamp")

    parsed = pd.Timestamp(timestamp)

    if parsed.tzinfo is None:
        if pd.isna(timezone) or not str(timezone).strip():
            raise ValueError("Missing timezone for timestamp")

        parsed = parsed.tz_localize(str(timezone))

    return parsed.isoformat()

def build_reservation_request(row):
    """
    Converts one ACN CSV record into the JSON payload
    expected by the reservation API.
    """

    site_id = str(row["siteID"])

    if site_id not in SITE_TO_CITY:
        raise ValueError(
            f"No city mapping configured for siteID: {site_id}"
        )

    city = SITE_TO_CITY.get(str(row["siteID"]))
    space_id = str(row["spaceID"])

    # Use an explicit port mapping if one exists.
    # Otherwise, use the original ACN spaceID.
    port_id = SPACE_TO_PORT.get(space_id, space_id)

    request = {
        "req_id": str(row["_id"]),
        "u_id": generate_user_id(row["sessionID"]),
        "home_city": city,
        "port_id": port_id,
        "start_time": convert_timestamp(
            row["connectionTime"],
            row["timezone"]
        ),
        "end_time": convert_timestamp(
            row["disconnectTime"],
            row["timezone"]
        )
    }

    return request

def validate_request(request):
    """
    Validates the generated reservation request.
    """

    assert request["req_id"], "Missing request ID"

    assert isinstance(
        request["u_id"], int
    ), "User ID must be an integer"

    assert request["home_city"] in (
        "city1", "city2", "city3"
    ), "Invalid home city"

    assert request["port_id"], "Missing port ID"

    start = pd.Timestamp(request["start_time"])
    end = pd.Timestamp(request["end_time"])

    assert end > start, "End time must be after start time"

    return True

def write_outcomes(rows, output_path):
    """
    Writes reservation outcomes to a CSV file.
    """

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=OUTCOME_COLUMNS
        )

        writer.writeheader()
        writer.writerows(rows)

    print(f"\nOutcome CSV saved to: {output_path}")

def load_workload(csv_path):
    """
    Loads the ACN workload CSV and verifies its columns.
    """

    df = pd.read_csv(csv_path)

    missing_columns = [
        column
        for column in REQUIRED_COLUMNS
        if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"CSV is missing required columns: {missing_columns}"
        )

    print(f"Loaded {len(df)} workload records.")

    return df


def generate_requests(df):
    """
    Converts CSV records into reservation requests.

    Invalid records are skipped and reported.
    """

    requests = []
    invalid_records = 0

    seen_ids = set()

    for index, row in df.iterrows():

        try:
            request = build_reservation_request(row)

            validate_request(request)

            if request["req_id"] in seen_ids:
                raise ValueError("Duplicate request ID")

            seen_ids.add(request["req_id"])
            requests.append(request)

        except (ValueError, AssertionError, TypeError) as error:

            print(
                f"Skipping row {index}: {error}"
            )

            invalid_records += 1

    print("\nRequest Generation Summary")
    print("--------------------------")
    print(f"Total CSV records:       {len(df)}")
    print(f"Valid requests:          {len(requests)}")
    print(f"Invalid records:         {invalid_records}")

    return requests


def submit_request(request):
    """
    Sends a reservation request to its home city API.
    The API endpoint is assumed to be POST /reserve.
    """

    import httpx

    city = request["home_city"]

    api_url = CITY_API_URLS[city]

    response = httpx.post(
        f"{api_url}/reserve",
        json=request,
        timeout=10.0
    )

    try:
        result = response.json()
    except Exception:
        result = {
            "message": response.text
        }

    return result, response.status_code


def main():

    parser = argparse.ArgumentParser(
        description="Generate ACN reservation requests."
    )

    parser.add_argument(
        "--csv",
        required=True,
        help="Path to the synthetic ACN workload CSV."
    )

    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Number of sample requests to display."
    )

    parser.add_argument(
        "--send",
        action="store_true",
        help="Submit requests to the city APIs."
    )

    parser.add_argument(
        "--method",
        default="unknown",
        help="Distributed method being tested."
    )

    parser.add_argument(
        "--scenario",
        default="normal",
        help="Test scenario: normal, crash, or partition."
    )

    parser.add_argument(
        "--run-id",
        default=None,
        help="Unique identifier for this run."
    )

    parser.add_argument(
        "--output",
        default="results/outcomes.csv",
        help="Path for the request outcome CSV."
    )

    parser.add_argument(
        "--during-fault",
        action="store_true",
        help="Mark all requests in this run as occurring during a fault."
    )
    args = parser.parse_args()

    # Load CSV
    df = load_workload(args.csv)

    # Display available site IDs for configuring mappings
    print("\nAvailable ACN site IDs:")
    print(df["siteID"].dropna().astype(str).unique())

    if not SITE_TO_CITY:
        raise ValueError(
            "\nConfigure SITE_TO_CITY at the top of "
            "load_generator.py before generating requests."
        )

    # Generate requests
    requests = generate_requests(df)

    # Display sample requests
    print("\nSample Reservation Requests")
    print("---------------------------")

    for request in requests[:args.limit]:
        print(json.dumps(request, indent=4))

    # Optional API submission
    if args.send:

        print("\nSubmitting reservation requests...")

        successful = 0
        failed = 0
        outcomes = []

        run_id = args.run_id or str(uuid.uuid4())

        for request in requests:

            request_time = datetime.now(timezone.utc).isoformat()
            try:
                result,http_status = submit_request(request)

                if not isinstance(result, dict):
                    result = {}

                status = str(
                    result.get("status", "")
                ).lower()

                accepted = (
                    result.get("accepted") is True
                    or status in ("accepted", "success", "reserved")
                )

                # If the API doesn't explicitly return accepted,
                # use the HTTP response as a fallback.
                if "accepted" not in result and not status:
                    accepted = 200 <= http_status < 300

                if accepted:
                    outcome_status = "accepted"
                    reject_reason = ""
                    successful += 1
                else:
                    outcome_status = "rejected"
                    reject_reason = (
                        result.get("reject_reason")
                        or result.get("reason")
                        or result.get("message")
                        or f"HTTP {http_status}"
                    )
                    failed += 1

                outcome = {
                    "run_id": run_id,
                    "method": args.method,
                    "scenario": args.scenario,
                    "request_time": request_time,
                    "home_city": request["home_city"],
                    "served_city": (
                        result.get("served_city")
                        or result.get("city")
                        or request["home_city"]
                        if accepted
                        else ""
                    ),
                    "port_id": (
                        result.get("port_id")
                        or request.get("port_id")
                        if accepted
                        else ""
                    ),
                    "status": outcome_status,
                    "reject_reason": reject_reason,
                    "during_fault": args.during_fault,
                }

                outcomes.append(outcome)

                print(
                    f"{request['req_id']}: "
                    f"{outcome_status}"
                )

            except Exception as error:

                failed += 1

                outcomes.append({
                    "run_id": run_id,
                    "method": args.method,
                    "scenario": args.scenario,
                    "request_time": request_time,
                    "home_city": request["home_city"],
                    "served_city": "",
                    "port_id": "",
                    "status": "rejected",
                    "reject_reason": str(error),
                    "during_fault": args.during_fault,
                })

                print(
                    f"{request['req_id']}: ERROR - {error}"
                )

        write_outcomes(
            outcomes,
            args.output
        )

        print("\nAPI Submission Summary")
        print("----------------------")
        print(f"Successful: {successful}")
        print(f"Failed:     {failed}")
        print(f"Total:    {len(outcomes)}")
        print(f"Run ID:   {run_id}")


if __name__ == "__main__":
    main()
