#!/usr/bin/env python3
"""Check every program file and write the site Ironstride reads.

    python3 scripts/build_catalog.py <repo root> <out dir>

Exit 0: writes <out>/catalog.json (live programs), <out>/testing/catalog.json (try-outs, seen only by
TestFlight builds), each program file at its path, and <out>/CNAME. Exit 1: prints every problem as
"<path>: <problem>" and writes nothing, so a broken file never reaches a phone.

The check reads a file the way Ironstride's decoder does (ProgramTemplate.swift, RunningPlan.swift): every
field it needs, of the right type, and no field it does not know, at every level. It also checks what the app's
library checks that this repo can know: the counts a week, the exercise ids (known-exercises.txt), names and
ids. Ironstride checks the whole file again when it downloads it.

Standard library only.
"""

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

FORMAT_VERSION = 1
DOMAIN = "programs.dannydominguez.dev"

LIFTING_FOLDERS = ("programs", "testing/programs")
RUNNING_FOLDERS = ("running-plans", "testing/running-plans")
PROGRAM_FOLDERS = LIFTING_FOLDERS + RUNNING_FOLDERS
FILES_ALLOWED_BESIDE_PROGRAMS = {".gitkeep", "README.md"}

WELL_FORMED_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")

RUNNING_GOALS = {"generalFitness", "fiveK", "tenK", "halfMarathon", "marathon"}
RUNNING_LEVELS = {"first", "faster"}
RUN_TYPES = {"easy", "long", "tempo", "intervals", "recovery", "race"}
RUN_EFFORTS = {"walk", "veryEasy", "easy", "steady", "tempo", "hard", "race"}
STEP_KINDS = {"warmUp", "run", "coolDown", "repeats"}
AMOUNT_FIELDS = ("minutes", "miles", "kilometers", "meters")
REPEAT_FIELDS = ("count", "run", "recover")


class FileProblem(Exception):
    """The first problem found in one file. Every file is checked, so every broken file is named."""


# MARK: - Values


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_string(value):
    return isinstance(value, str)


def one_of(allowed):
    def check(value):
        return isinstance(value, str) and value in allowed
    check.description = "one of " + ", ".join(sorted(allowed))
    return check


def describe(check):
    return getattr(check, "description", {
        is_int: "a whole number",
        is_number: "a number",
        is_string: "text",
    }.get(check, "a value"))


def fields(value, where, required, optional=(), checks=None):
    """The object's fields, after refusing a field it does not have and checking the type of each."""
    if not isinstance(value, dict):
        raise FileProblem(f"{where} is not an object")
    known = set(required) | set(optional)
    for key in value:
        if key not in known:
            raise FileProblem(f'{where}: "{key}" is not a field here; the fields are {", ".join(sorted(known))}')
    for key in required:
        if key not in value or value[key] is None:
            raise FileProblem(f'{where}: "{key}" is missing')
    for key, check in (checks or {}).items():
        if key in value and value[key] is not None and not check(value[key]):
            raise FileProblem(f'{where}: "{key}" must be {describe(check)}')
    return value


def list_of(value, where, key):
    items = value[key]
    if not isinstance(items, list):
        raise FileProblem(f'{where}: "{key}" must be a list')
    return items


def well_formed_ids(ids, where, what):
    seen = set()
    for item_id in ids:
        if not WELL_FORMED_ID.fullmatch(item_id):
            raise FileProblem(f'{where}: {what} id "{item_id}" is not lowercase words joined by hyphens')
        if item_id in seen:
            raise FileProblem(f'{where}: {what} id "{item_id}" is used twice')
        seen.add(item_id)


def not_blank(value, where, key):
    if not value[key].strip():
        raise FileProblem(f'{where}: "{key}" is empty')


# MARK: - A lifting program


def check_lifting(program, known_exercises):
    """Returns (summary fields for the catalog). Raises FileProblem."""
    where = "the program"
    fields(program, where, ["id", "name", "summary", "daysPerWeek", "phases"], checks={
        "id": is_string, "name": is_string, "summary": is_string, "daysPerWeek": is_int,
    })
    not_blank(program, where, "name")
    not_blank(program, where, "summary")
    days_per_week = program["daysPerWeek"]
    if not 1 <= days_per_week <= 7:
        raise FileProblem(f'"daysPerWeek" is {days_per_week}; a program trains 1 to 7 days a week')
    phases = list_of(program, where, "phases")
    if not phases:
        raise FileProblem("the program has no phase")
    for phase_number, phase in enumerate(phases, start=1):
        where = f"phase {phase_number}"
        fields(phase, where, ["name", "weekCount", "days"], ["note"], checks={
            "name": is_string, "weekCount": is_int, "note": is_string,
        })
        not_blank(phase, where, "name")
        if phase["weekCount"] < 1:
            raise FileProblem(f'{where}: "weekCount" must be 1 or more')
        days = list_of(phase, where, "days")
        if len(days) != days_per_week:
            raise FileProblem(f"{where} has {len(days)} days; the program trains {days_per_week} days a week")
        for day_number, day in enumerate(days, start=1):
            where = f"phase {phase_number}, day {day_number}"
            fields(day, where, ["id", "title", "exercises"], ["note"], checks={
                "id": is_string, "title": is_string, "note": is_string,
            })
            not_blank(day, where, "title")
            exercises = list_of(day, where, "exercises")
            if not exercises:
                raise FileProblem(f"{where} has no exercise")
            for exercise_number, exercise in enumerate(exercises, start=1):
                check_exercise(exercise, f"{where}, exercise {exercise_number}", known_exercises)
        well_formed_ids([day["id"] for day in days], f"phase {phase_number}", "day")
    return {
        "kind": "lift",
        "daysPerWeek": days_per_week,
        "weeks": sum(phase["weekCount"] for phase in phases),
    }


def check_exercise(exercise, where, known_exercises):
    fields(exercise, where, ["exerciseID", "sets", "restSeconds"],
           ["repetitions", "holdSeconds", "supersetGroup", "note"], checks={
               "exerciseID": is_string, "sets": is_int, "restSeconds": is_int,
               "supersetGroup": is_string, "note": is_string,
           })
    exercise_id = exercise["exerciseID"]
    if exercise_id not in known_exercises:
        raise FileProblem(
            f'{where}: "{exercise_id}" is not an exercise Ironstride knows; add it to known-exercises.txt '
            "once an Ironstride that has it is live on the App Store"
        )
    targets = [key for key in ("repetitions", "holdSeconds") if exercise.get(key) is not None]
    if len(targets) != 1:
        raise FileProblem(f'{where} ({exercise_id}) needs exactly one of "repetitions" and "holdSeconds"')
    target = exercise[targets[0]]
    if not (isinstance(target, list) and len(target) == 2 and all(is_int(n) for n in target) and target[0] <= target[1]):
        raise FileProblem(
            f'{where} ({exercise_id}): "{targets[0]}" is two whole numbers, the lowest then the highest, such as [8, 12]'
        )


# MARK: - A running plan


def check_running(plan):
    where = "the plan"
    fields(plan, where, ["id", "name", "summary", "startingPoint", "goal", "level", "runsPerWeek", "weeks"], checks={
        "id": is_string, "name": is_string, "summary": is_string, "startingPoint": is_string,
        "goal": one_of(RUNNING_GOALS), "level": one_of(RUNNING_LEVELS), "runsPerWeek": is_int,
    })
    not_blank(plan, where, "name")
    not_blank(plan, where, "summary")
    not_blank(plan, where, "startingPoint")
    runs_per_week = plan["runsPerWeek"]
    if not 2 <= runs_per_week <= 6:
        raise FileProblem(f'"runsPerWeek" is {runs_per_week}; a plan has 2 to 6 runs a week')
    weeks = list_of(plan, where, "weeks")
    if not weeks:
        raise FileProblem("the plan has no week")
    run_ids = []
    for week_number, week in enumerate(weeks, start=1):
        where = f"week {week_number}"
        fields(week, where, ["phase", "runs"], checks={"phase": is_string})
        not_blank(week, where, "phase")
        runs = list_of(week, where, "runs")
        if len(runs) != runs_per_week:
            raise FileProblem(f"{where} has {len(runs)} runs; the plan has {runs_per_week} runs a week")
        for run_number, run in enumerate(runs, start=1):
            where = f"week {week_number}, run {run_number}"
            fields(run, where, ["id", "type", "steps"], ["note"], checks={
                "id": is_string, "type": one_of(RUN_TYPES), "note": is_string,
            })
            steps = list_of(run, where, "steps")
            if not steps:
                raise FileProblem(f"{where} has no step")
            for step_number, step in enumerate(steps, start=1):
                check_step(step, f"{where}, step {step_number}")
            run_ids.append(run["id"])
    well_formed_ids(run_ids, "the plan", "run")
    return {"kind": "run", "runsPerWeek": runs_per_week, "weeks": len(weeks)}


def check_step(step, where):
    fields(step, where, ["kind"], ("effort",) + AMOUNT_FIELDS + REPEAT_FIELDS, checks={"kind": one_of(STEP_KINDS)})
    if step["kind"] == "repeats":
        if any(key in step for key in ("effort",) + AMOUNT_FIELDS):
            raise FileProblem(f"{where}: repeats take count, run and recover only")
        fields(step, where, ["kind", "count", "run", "recover"], checks={"count": is_int})
        check_segment(step["run"], f"{where}, run")
        check_segment(step["recover"], f"{where}, recover")
    else:
        if any(key in step for key in REPEAT_FIELDS):
            raise FileProblem(f"{where}: only repeats take count, run and recover")
        segment = {key: value for key, value in step.items() if key != "kind"}
        check_segment(segment, where)


def check_segment(segment, where):
    fields(segment, where, ["effort"], AMOUNT_FIELDS, checks={
        "effort": one_of(RUN_EFFORTS), "minutes": is_int,
        "miles": is_number, "kilometers": is_number, "meters": is_number,
    })
    amounts = [key for key in AMOUNT_FIELDS if segment.get(key) is not None]
    if len(amounts) != 1:
        raise FileProblem(f"{where}: an amount is exactly one of minutes, miles, kilometers or meters")


# MARK: - Files


def read_json(data):
    """JSON as Ironstride's decoder reads it: UTF-8, an object, no key twice, no NaN or Infinity."""
    def no_key_twice(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                raise FileProblem(f'"{key}" is written twice')
            seen[key] = value
        return seen

    def refuse_constant(name):
        raise FileProblem(f"{name} is not JSON")

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=no_key_twice, parse_constant=refuse_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise FileProblem(f"not JSON: {error}")


def check_file(path, folder, data, known_exercises):
    """The catalog entry for one program file, or FileProblem."""
    stem = path.stem
    if not WELL_FORMED_ID.fullmatch(stem):
        raise FileProblem("the file name must be lowercase words joined by hyphens, such as strength-for-runners.json")
    value = read_json(data)
    if not isinstance(value, dict):
        raise FileProblem("the file is not a program: it must be a JSON object")
    is_lifting_folder = folder in LIFTING_FOLDERS
    looks_running = "runsPerWeek" in value or "weeks" in value
    looks_lifting = "daysPerWeek" in value or "phases" in value
    if is_lifting_folder and looks_running and not looks_lifting:
        raise FileProblem("this is a running plan; running plans go in running-plans/")
    if not is_lifting_folder and looks_lifting and not looks_running:
        raise FileProblem("this is a lifting program; lifting programs go in programs/")
    shape = check_lifting(value, known_exercises) if is_lifting_folder else check_running(value)
    entry = {
        "id": stem,
        "formatVersion": FORMAT_VERSION,
        "kind": shape["kind"],
        "name": value["name"],
        "summary": value["summary"],
    }
    entry.update({key: shape[key] for key in ("daysPerWeek", "runsPerWeek") if key in shape})
    entry.update({
        "weeks": shape["weeks"],
        "path": f"{folder}/{path.name}",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
    })
    return entry


def catalog(entries):
    return {
        "formatVersion": FORMAT_VERSION,
        "programs": sorted(entries, key=lambda entry: (entry["name"].casefold(), entry["path"])),
    }


def build(repo_root):
    """(live catalog, testing catalog, problems) for the repo at repo_root."""
    repo_root = Path(repo_root)
    known_exercises = {
        line.strip() for line in (repo_root / "known-exercises.txt").read_text().splitlines() if line.strip()
    }
    live, testing, problems = [], [], []
    testing_root = repo_root / "testing"
    if testing_root.is_dir():
        for path in sorted(testing_root.iterdir()):
            if path.name not in FILES_ALLOWED_BESIDE_PROGRAMS and f"testing/{path.name}" not in PROGRAM_FOLDERS:
                problems.append(f"testing/{path.name}: try-outs go in testing/programs/ or testing/running-plans/")
    for folder in PROGRAM_FOLDERS:
        directory = repo_root / folder
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            relative = f"{folder}/{path.name}"
            if path.is_dir():
                problems.append(f"{relative}: a folder cannot sit inside {folder}/; put program files there directly")
                continue
            if path.name in FILES_ALLOWED_BESIDE_PROGRAMS:
                continue
            if path.suffix != ".json":
                problems.append(f"{relative}: only .json program files, .gitkeep and README.md may sit in {folder}/")
                continue
            try:
                entry = check_file(path, folder, path.read_bytes(), known_exercises)
            except FileProblem as problem:
                problems.append(f"{relative}: {problem}")
                continue
            (testing if folder.startswith("testing/") else live).append(entry)
    return catalog(live), catalog(testing), problems


def write_site(repo_root, out, live, testing):
    out.mkdir(parents=True)
    for entry in live["programs"] + testing["programs"]:
        destination = out / entry["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo_root / entry["path"], destination)
    (out / "testing").mkdir(exist_ok=True)
    (out / "catalog.json").write_text(json.dumps(live, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "testing" / "catalog.json").write_text(json.dumps(testing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "CNAME").write_text(DOMAIN + "\n")


def main(arguments):
    if len(arguments) != 2:
        print("usage: build_catalog.py <repo root> <out dir>", file=sys.stderr)
        return 2
    repo_root, out = Path(arguments[0]), Path(arguments[1])
    live, testing, problems = build(repo_root)
    if problems:
        print("Nothing was published. Fix these and push again:")
        for problem in problems:
            print(problem)
        return 1
    if out.exists():
        print(f"{out} already exists; give an empty place to write the site", file=sys.stderr)
        return 2
    write_site(repo_root, out, live, testing)
    print(f"{len(live['programs'])} programs live, {len(testing['programs'])} to try out")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
