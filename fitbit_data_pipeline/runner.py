import csv
import time

from fitbit_data_pipeline.Classes.DataCollector import DataCollector
from fitbit_data_pipeline.Classes.Participant import Participant, Device
from fitbit_data_pipeline.Classes.PManager import ParticipantManager
import config as cfg
import os
import fitbit_data_pipeline.Utility as util

client_id = os.getenv("client_id")
client_secret = os.getenv("client_secret")
redirect_uri = cfg.REDIRECT_URI


SKIP_FILE = "participants_skip.txt"


def load_skip_list(path):
    """Participant IDs to leave out of a run: one per line; blank lines and text after '#' are ignored.
    A missing file means nobody is skipped."""
    if not os.path.exists(path):
        return set()
    with open(path, "r") as file:
        return {line.split("#", 1)[0].strip() for line in file} - {""}


def downloaded_pids(output_path):
    """Participants already in the output: those with step data in all_step_counts.csv."""
    path = os.path.join(output_path, "all_step_counts.csv")
    if not os.path.exists(path):
        return set()
    import pandas as pd
    return set(pd.read_csv(path, usecols=["pid"], dtype={"pid": str})["pid"].str.strip())


def write_rar(output_path, presets):
    """Compute RAR measures from all step data in output_path and write rar_<preset>.csv for each preset.
    Runs on the whole merged file, so the RAR files always cover every participant downloaded so far."""
    from fitbit_data_pipeline import rar
    import pandas as pd
    steps_path = os.path.join(output_path, "all_step_counts.csv")
    if not os.path.exists(steps_path):
        return []
    steps = pd.read_csv(steps_path, dtype={"pid": str})
    written = []
    for preset in presets:
        result = rar.compute_rar(steps, preset=preset)
        path = os.path.join(output_path, f"rar_{preset}.csv")
        result.to_csv(path, index=False)
        print(f"RAR ({preset}): {result.pid.nunique()} participants, {len(result)} days written to {path}")
        written.append(path)
    return written


def parse_args(argv=None):
    import argparse
    parser = argparse.ArgumentParser(
        prog="fitbit-app",
        description="Collect data for the participants in participants_.csv. Participants already in "
                    "processed_data/ and those listed in participants_skip.txt are skipped.")
    parser.add_argument("--refresh", nargs="+", metavar="PID", default=[],
                        help="download these participants again even if they are already in processed_data/")
    parser.add_argument("--refresh-all", action="store_true",
                        help="download every participant in the file again (the skip list still applies)")
    from fitbit_data_pipeline.rar import PRESETS
    parser.add_argument("--rar-preset", nargs="+", choices=sorted(PRESETS), default=["original"], metavar="PRESET",
                        help="RAR processing preset(s) to write after the download, as rar_<preset>.csv "
                             f"(default: original; choices: {', '.join(sorted(PRESETS))})")
    parser.add_argument("--no-rar", action="store_true", help="do not compute RAR measures")
    return parser.parse_args(argv)


def execute(argv=None):
    args = parse_args(argv)
    root_folder = os.getcwd()
    print(f"Root folder: {root_folder}")
    output_path = os.path.join(root_folder, "logs")
    os.makedirs(output_path, exist_ok=True)
    data_collector = DataCollector(client_id, client_secret, redirect_uri)
    participant_manager = ParticipantManager()
    log = util.get_logger()

    try:
        with open(root_folder+'/participants_.csv', "r") as file:
            p_data = csv.DictReader(file)
            ##print("I got here")
            #log.info("Welcome Here!")
            participants = []
            devices = []
            skip = load_skip_list(os.path.join(root_folder, SKIP_FILE))
            if skip:
                print(f"Skipping {len(skip)} participant(s) listed in {SKIP_FILE}")
            done = set() if args.refresh_all else downloaded_pids(os.path.join(root_folder, "processed_data"))
            done -= set(args.refresh)
            n_done = 0
            for p in p_data:
                pid = p["pid"].strip()
                if pid in skip:
                    log.info(f"{pid} is listed in {SKIP_FILE} and is skipped")
                    continue
                if pid in done:
                    n_done += 1
                    log.info(f"{pid} is already in processed_data and is skipped (use --refresh {pid} to download again)")
                    continue
                #print(p["pid"] + p["age"] )
               # print(p["study_period"].split(',') )
                try:
                    participant = Participant(p["pid"], p["age"], p["study_period"].split(','), p["collection_dates"].split(';'))
                    participants.append(participant)
                    device = Device(p["fitbit_id"], p["device_model"])
                    devices.append(device)
                except Exception as e:
                    log.error(f"Skipping - {e}")
            if n_done:
                print(f"Skipping {n_done} participant(s) already in processed_data (use --refresh to download again)")
            if not participants:
                print("Nobody to download.")
            for participant, device in zip(participants, devices):
                try:
                    participant_manager.add_participant(participant)
                    participant_manager.add_device(device)

                    participant_manager.assign_device_to_participant(participant.participant_id,device.device_id)
                    participant.assigned_fitbit = device.device_id
                    data_collector.get_fitbit_oauth(participant, participant_manager)
                    time.sleep(3)
                except Exception as e:
                    participant_manager.participants_error.append(participant.participant_id)
                    log.info(f"Participant {participant.participant_id} returned with error {e} and thus skipping")
            # Collect Data for All Participants
            if participants:
                data_collector.collect_fitbit_data(participant_manager)


            for participant in participants:
                session = participant_manager.get_participant_session(participant.participant_id)
                if session:
                    participant_manager.end_session(session, participant.study_period[1])
    except FileNotFoundError:
        print("Opps! No participant file found. Are you sure you have participants_.csv in fitbit_data_pipeline directory?.")
        return
    if not args.no_rar:
        try:
            write_rar(os.path.join(root_folder, "processed_data"), args.rar_preset)
        except Exception as e:
            log.error(f"RAR measures could not be computed: {e}")
            print(f"RAR measures could not be computed: {e}")

