def start_server():
    from fitbit_data_pipeline.auth.app_server import app
    app.run(ssl_context='adhoc', port=105)


def run_pipeline():
    from fitbit_data_pipeline.runner import execute
    execute()

def run_rar(argv=None):
    """Compute rest-activity rhythm measures from a minute-level step-count CSV.

    Example: fitbit-rar processed_data/all_step_counts.csv rar.csv --preset noon_centre
    """
    import argparse
    import pandas as pd
    from fitbit_data_pipeline import rar

    parser = argparse.ArgumentParser(prog="fitbit-rar", description=run_rar.__doc__.splitlines()[0])
    parser.add_argument("input", help="step-count CSV (columns pid, date, time, activity_steps)")
    parser.add_argument("output", help="output CSV, one row per participant-day")
    parser.add_argument("--preset", choices=sorted(rar.PRESETS), default="original",
                        help="processing preset (default: original, the paper's primary processing)")
    parser.add_argument("--day-boundary", choices=["midnight", "noon"])
    parser.add_argument("--ties", choices=["earliest", "centre"])
    parser.add_argument("--min-daily-steps", type=float)
    parser.add_argument("--min-m10", type=float)
    parser.add_argument("--keep-edge-days", action="store_true", help="do not drop the first and last day")
    parser.add_argument("--is-method", choices=["minute", "hourly"])
    parser.add_argument("--value-col", default="activity_steps")
    parser.add_argument("--dayfirst", action="store_true", help="dates are written dd/mm/yyyy")
    args = parser.parse_args(argv)

    options = {k: v for k, v in dict(day_boundary=args.day_boundary, ties=args.ties,
                                     min_daily_steps=args.min_daily_steps, min_m10=args.min_m10,
                                     is_method=args.is_method).items() if v is not None}
    if args.keep_edge_days:
        options["exclude_edge_days"] = False
    result = rar.compute_rar(pd.read_csv(args.input), preset=args.preset, value_col=args.value_col,
                             dayfirst=args.dayfirst, **options)
    result.to_csv(args.output, index=False)
    print(f"RAR measures for {result.pid.nunique()} participants, {len(result)} days written to {args.output}")
