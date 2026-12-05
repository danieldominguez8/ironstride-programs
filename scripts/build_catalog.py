#!/usr/bin/env python3
"""Check every program file and write the site Ironstride reads.

    python3 scripts/build_catalog.py <repo root> <out dir>

Exit 0: writes <out>/catalog.json (live programs), <out>/testing/catalog.json (try-outs, seen only by
TestFlight builds) and each program file at its path. Every path in both catalogs is from the site's root.
Exit 1: prints every problem as "<path>: <problem>" and writes nothing, so a broken file never reaches a phone.
Exit 2: wrong arguments, or <out> already exists.

The site's address (programs.dannydominguez.dev) is set in the repo's Pages settings, not by this script.

The check reads a file the way Ironstride's decoder does (ProgramTemplate.swift, RunningPlan.swift): every
field it needs, of the right type, and no field it does not know, at every level. It also checks what the app's
library checks that this repo can know: the counts a week, the exercise ids (known-exercises.txt), names and
ids. It is stricter than the app in harmless ways: a whole number must be written without a decimal point, a key
may not be written twice, and no whole number may be beyond what a phone's whole numbers hold. Ranges (sets, rest, distances) are left to the app, which checks the whole
file again when it downloads it; files made by its editor always pass.

Standard library only.
"""

import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

FORMAT_VERSION = 1
# Swift's Int on a phone.
LARGEST_INT = 2**63 - 1
# The longest a lifting phase lasts: the app's editor stops there, and the app refuses a file past it
# (ProgramPhase.maximumWeekCount in the Ironstride repo).
MAXIMUM_WEEKS_PER_PHASE = 16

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
    return isinstance(value, int) and not isinstance(value, bool) and -LARGEST_INT - 1 <= value <= LARGEST_INT


def is_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) if isinstance(value, float) else abs(value) <= LARGEST_INT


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
    all_days = []
    for phase_number, phase in enumerate(phases, start=1):
        where = f"phase {phase_number}"
        fields(phase, where, ["name", "weekCount", "days"], ["note"], checks={
            "name": is_string, "weekCount": is_int, "note": is_string,
        })
        not_blank(phase, where, "name")
        if not 1 <= phase["weekCount"] <= MAXIMUM_WEEKS_PER_PHASE:
            raise FileProblem(f'{where}: "weekCount" is {phase["weekCount"]}; a phase lasts 1 to {MAXIMUM_WEEKS_PER_PHASE} weeks')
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
        all_days += days
    # A planned session names its day by its id, across the whole program.
    well_formed_ids([day["id"] for day in all_days], "the program", "day")
    weeks = sum(phase["weekCount"] for phase in phases)
    if not is_int(weeks):
        raise FileProblem("the phases' weeks add up to more than a phone can count")
    return {"kind": "lift", "daysPerWeek": days_per_week, "weeks": weeks}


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
    """JSON as Ironstride's decoder reads it: UTF-8, no key twice, no NaN or Infinity."""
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
        value = json.loads(data.decode("utf-8"), object_pairs_hook=no_key_twice, parse_constant=refuse_constant)
    except (UnicodeDecodeError, ValueError) as error:  # ValueError covers JSONDecodeError and a number too long to read
        raise FileProblem(f"not JSON: {error}")
    except RecursionError:
        raise FileProblem("not JSON a phone reads: it is nested too deeply")
    try:
        # An escaped half of a character pair ("\ud800") reads in Python but not on a phone.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except RecursionError:
        raise FileProblem("not JSON a phone reads: it is nested too deeply")
    except UnicodeEncodeError:
        raise FileProblem("not JSON: it holds a broken character")
    return value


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
    live, testing, problems, _ = read_repo(repo_root)
    return live, testing, problems


def read_repo(repo_root):
    """(live catalog, testing catalog, problems, bytes of each file by its path)."""
    repo_root = Path(repo_root)
    exercises_file = repo_root / "known-exercises.txt"
    if not exercises_file.is_file():
        return catalog([]), catalog([]), ["known-exercises.txt: missing; it lists the exercises Ironstride knows"], {}
    try:
        exercise_lines = exercises_file.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        return catalog([]), catalog([]), [f"known-exercises.txt: could not be read: {error}"], {}
    known_exercises = {line.strip() for line in exercise_lines if line.strip()}
    live, testing, problems, file_bytes = [], [], [], {}
    testing_root = repo_root / "testing"
    if testing_root.is_dir():
        for path in sorted(testing_root.iterdir()):
            if path.name not in FILES_ALLOWED_BESIDE_PROGRAMS and f"testing/{path.name}" not in PROGRAM_FOLDERS:
                problems.append(f"testing/{path.name}: try-outs go in testing/programs/ or testing/running-plans/")
    for folder in PROGRAM_FOLDERS:
        directory = repo_root / folder
        if directory.is_symlink() or (folder.startswith("testing/") and testing_root.is_symlink()):
            problems.append(f"{folder}: a link is not a folder of programs; keep the real folder")
            continue
        if not directory.is_dir():
            problems.append(f"{folder}: missing; keep the folder (with its .gitkeep) even when it holds no program")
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
            if path.is_symlink():
                problems.append(f"{relative}: a link is not a program file; upload the file itself")
                continue
            try:
                data = path.read_bytes()
            except OSError as error:
                problems.append(f"{relative}: could not be read: {error.strerror}")
                continue
            try:
                entry = check_file(path, folder, data, known_exercises)
            except FileProblem as problem:
                problems.append(f"{relative}: {problem}")
                continue
            file_bytes[relative] = data
            (testing if folder.startswith("testing/") else live).append(entry)
    return catalog(live), catalog(testing), problems, file_bytes


def write_site(out, live, testing, file_bytes):
    """Writes the site beside <out> and moves it into place whole, so a failure leaves no half-written site.
    The files are the bytes that were checked and hashed, not read again."""
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".site-", dir=out.parent))
    try:
        # mkdtemp makes a folder only its owner can read; Pages needs the whole site readable by all, whatever
        # the umask (set below, once everything is written).
        write_files(staging, live, testing, file_bytes)
        for folder, _, files in os.walk(staging):
            os.chmod(folder, 0o755)
            for name in files:
                os.chmod(os.path.join(folder, name), 0o644)
        staging.rename(out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def write_files(staging, live, testing, file_bytes):
    for entry in live["programs"] + testing["programs"]:
        destination = staging / entry["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(file_bytes[entry["path"]])
    (staging / "testing").mkdir(exist_ok=True)
    (staging / "catalog.json").write_text(json.dumps(live, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (staging / "testing" / "catalog.json").write_text(json.dumps(testing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(arguments):
    if len(arguments) != 2:
        print("usage: build_catalog.py <repo root> <out dir>", file=sys.stderr)
        return 2
    repo_root, out = Path(arguments[0]), Path(arguments[1])
    live, testing, problems, file_bytes = read_repo(repo_root)
    if problems:
        print("Nothing was published. Fix these and push again:")
        for problem in problems:
            print(problem)
        return 1
    if out.exists():
        print(f"{out} already exists; give an empty place to write the site", file=sys.stderr)
        return 2
    write_site(out, live, testing, file_bytes)
    print(f"{len(live['programs'])} programs live, {len(testing['programs'])} to try out")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
