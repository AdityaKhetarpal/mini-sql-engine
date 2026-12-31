"""Turn Cricsheet's IPL files into the three CSV tables in data/.

    python scripts/build_tables.py ipl_csv2.zip --seasons 3

Get the zip from https://cricsheet.org/downloads/ipl_csv2.zip. The data is by Cricsheet, under the
Open Data Commons Attribution License.
"""

import argparse
import csv
import io
import zipfile
from pathlib import Path

DATA = Path(__file__).parent.parent / "data"
MATCHES = """
    match_id season day match_number venue city team1 team2 toss_winner toss_decision
    winner win_by_runs win_by_wickets result player_of_match
    """.split()  # noqa: SIM905
DELIVERIES = """
    match_id innings over ball batting_team batter non_striker bowler runs_off_bat extras
    wides noballs byes legbyes wicket_type player_out
    """.split()  # noqa: SIM905


def rows(archive: zipfile.ZipFile, name: str) -> list[list[str]]:
    with archive.open(name) as file:
        return list(csv.reader(io.TextIOWrapper(file, "utf-8", newline="")))


def read_match(archive: zipfile.ZipFile, match_id: str) -> tuple[dict[str, str], list[list[str]]]:
    info: dict[str, str] = {}
    teams: list[str] = []
    players: list[list[str]] = []
    for kind, key, *values in rows(archive, f"{match_id}_info.csv"):
        if kind != "info":
            continue
        if key == "team":
            teams.append(values[0])
        elif key == "player":
            players.append([match_id, values[0], values[1]])
        else:
            info.setdefault(key, values[0])  # a match over two days keeps the first date
    team1, team2 = teams
    match = {
        "match_id": match_id,
        "season": info["season"],
        "day": info["date"].replace("/", "-"),
        "match_number": info.get("match_number", ""),
        "venue": info["venue"],
        "city": info.get("city", ""),
        "team1": team1,
        "team2": team2,
        "toss_winner": info.get("toss_winner", ""),
        "toss_decision": info.get("toss_decision", ""),
        "winner": info.get("winner", info.get("eliminator", "")),
        "win_by_runs": info.get("winner_runs", ""),
        "win_by_wickets": info.get("winner_wickets", ""),
        "result": info.get("outcome", "win"),
        "player_of_match": info.get("player_of_match", ""),
    }
    return match, players


def read_deliveries(archive: zipfile.ZipFile, match_id: str) -> list[list[str]]:
    header, *balls = rows(archive, f"{match_id}.csv")
    made = []
    for values in balls:
        ball = dict(zip(header, values, strict=True))
        over, number = ball["ball"].split(".")
        made.append(
            [
                match_id,
                ball["innings"],
                over,  # the first over is 0, as in the source
                number,
                ball["batting_team"],
                ball["striker"],
                ball["non_striker"],
                ball["bowler"],
                ball["runs_off_bat"],
                ball["extras"],
                *(ball[kind] or "0" for kind in ("wides", "noballs", "byes", "legbyes")),
                ball["wicket_type"],
                ball["player_dismissed"],
            ]
        )
    return made


def write(name: str, header: list[str], lines: list[list[str]]) -> None:
    with (DATA / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(lines)
    print(f"{name}.csv: {len(lines):,} rows")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip")
    parser.add_argument("--seasons", type=int, default=3, help="keep only the latest ones")
    args = parser.parse_args()
    matches, players = [], []
    with zipfile.ZipFile(args.zip) as archive:
        names = archive.namelist()
        for match_id in sorted(n[: -len("_info.csv")] for n in names if n.endswith("_info.csv")):
            match, squad = read_match(archive, match_id)
            matches.append(match)
            players += squad
        matches.sort(key=lambda m: (m["day"], int(m["match_id"])))
        seasons = sorted({m["season"] for m in matches})[-args.seasons :]
        matches = [m for m in matches if m["season"] in seasons]
        kept = [m["match_id"] for m in matches]
        deliveries = [row for match_id in kept for row in read_deliveries(archive, match_id)]
    DATA.mkdir(exist_ok=True)
    write("matches", MATCHES, [[m[c] for c in MATCHES] for m in matches])
    write("players", ["match_id", "team", "player"], [p for p in players if p[0] in set(kept)])
    write("deliveries", DELIVERIES, deliveries)


if __name__ == "__main__":
    main()
