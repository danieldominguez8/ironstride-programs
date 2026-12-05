"""Tests for scripts/build_catalog.py. Run: python3 -m unittest discover -s tests -v"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import build_catalog  # noqa: E402

FIXTURES = REPO_ROOT / "tests" / "fixtures"


def lifting_program():
    return json.loads((FIXTURES / "lifting.json").read_text())


def running_plan():
    return json.loads((FIXTURES / "running.json").read_text())


class RepoTestCase(unittest.TestCase):
    """Each test gets an empty repo with the program folders and known-exercises.txt."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.repo = Path(self.temporary.name) / "repo"
        for folder in build_catalog.PROGRAM_FOLDERS:
            (self.repo / folder).mkdir(parents=True)
        shutil.copy(REPO_ROOT / "known-exercises.txt", self.repo / "known-exercises.txt")

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, relative_path, content):
        path = self.repo / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content if isinstance(content, bytes) else json.dumps(content, indent=2).encode()
        path.write_bytes(data)
        return data

    def problems(self):
        return build_catalog.build(self.repo)[2]

    def assert_one_problem_naming(self, path, *words):
        problems = self.problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith(f"{path}: "), problems)
        for word in words:
            self.assertIn(word, problems[0])


class TheCatalog(RepoTestCase):
    def test_a_good_lifting_program_and_running_plan_make_the_catalog(self):
        lifting_bytes = self.write("programs/strength-for-runners.json", lifting_program())
        running = running_plan()
        running["name"] = "A First 5K"
        running_bytes = self.write("running-plans/my-first-5k.json", running)

        live, testing, problems = build_catalog.build(self.repo)

        self.assertEqual(problems, [])
        self.assertEqual(testing, {"formatVersion": 1, "programs": []})
        lifting = lifting_program()
        self.assertEqual(live, {
            "formatVersion": 1,
            "programs": [
                {
                    "id": "my-first-5k",
                    "formatVersion": 1,
                    "kind": "run",
                    "name": "A First 5K",
                    "summary": running["summary"],
                    "runsPerWeek": running["runsPerWeek"],
                    "weeks": len(running["weeks"]),
                    "path": "running-plans/my-first-5k.json",
                    "sha256": hashlib.sha256(running_bytes).hexdigest(),
                    "bytes": len(running_bytes),
                },
                {
                    "id": "strength-for-runners",
                    "formatVersion": 1,
                    "kind": "lift",
                    "name": lifting["name"],
                    "summary": lifting["summary"],
                    "daysPerWeek": lifting["daysPerWeek"],
                    "weeks": sum(phase["weekCount"] for phase in lifting["phases"]),
                    "path": "programs/strength-for-runners.json",
                    "sha256": hashlib.sha256(lifting_bytes).hexdigest(),
                    "bytes": len(lifting_bytes),
                },
            ],
        })

    def test_the_id_inside_the_file_is_not_the_programs_identity(self):
        program = lifting_program()
        program["id"] = "something-else-entirely"
        self.write("programs/strength.json", program)
        live, _, problems = build_catalog.build(self.repo)
        self.assertEqual(problems, [])
        self.assertEqual(live["programs"][0]["id"], "strength")

    def test_the_testing_catalog_holds_only_testing_files(self):
        self.write("programs/strength.json", lifting_program())
        self.write("testing/programs/strength.json", lifting_program())
        self.write("testing/running-plans/new-plan.json", running_plan())

        live, testing, problems = build_catalog.build(self.repo)

        self.assertEqual(problems, [])
        self.assertEqual([entry["path"] for entry in live["programs"]], ["programs/strength.json"])
        self.assertEqual(
            sorted(entry["path"] for entry in testing["programs"]),
            ["testing/programs/strength.json", "testing/running-plans/new-plan.json"],
        )

    def test_an_empty_repo_makes_empty_catalogs(self):
        live, testing, problems = build_catalog.build(self.repo)
        self.assertEqual(problems, [])
        self.assertEqual(live, {"formatVersion": 1, "programs": []})
        self.assertEqual(testing, {"formatVersion": 1, "programs": []})


class TheCheck(RepoTestCase):
    def test_not_json_is_a_problem(self):
        self.write("programs/broken.json", b'{"id": "broken", ')
        self.assert_one_problem_naming("programs/broken.json", "JSON")

    def test_a_repeated_key_or_nan_is_not_json_the_app_reads(self):
        self.write("programs/repeated.json", b'{"id": "a", "id": "b"}')
        self.write("running-plans/nan.json", b'{"runsPerWeek": NaN}')
        problems = self.problems()
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any(p.startswith("programs/repeated.json: ") and "twice" in p for p in problems), problems)
        self.assertTrue(any(p.startswith("running-plans/nan.json: ") for p in problems), problems)

    def test_an_unknown_key_at_any_level_is_a_problem(self):
        places = [
            lambda p: p,
            lambda p: p["phases"][0],
            lambda p: p["phases"][0]["days"][0],
            lambda p: p["phases"][0]["days"][0]["exercises"][0],
        ]
        for place in places:
            with self.subTest(place=place):
                program = lifting_program()
                place(program)["notes"] = "misspelled"
                self.write("programs/strength.json", program)
                self.assert_one_problem_naming("programs/strength.json", '"notes"')

        (self.repo / "programs/strength.json").unlink()
        running_places = [
            lambda p: p,
            lambda p: p["weeks"][0],
            lambda p: p["weeks"][0]["runs"][0],
            lambda p: p["weeks"][0]["runs"][0]["steps"][0],
        ]
        for place in running_places:
            with self.subTest(place=place):
                plan = running_plan()
                place(plan)["extra"] = 1
                self.write("running-plans/plan.json", plan)
                self.assert_one_problem_naming("running-plans/plan.json", '"extra"')

    def test_a_missing_or_wrongly_typed_key_at_any_level_is_a_problem(self):
        cases = [
            (lambda p: p.pop("summary"), "summary"),
            (lambda p: p.update(daysPerWeek="3"), "daysPerWeek"),
            (lambda p: p.update(daysPerWeek=True), "daysPerWeek"),
            (lambda p: p.update(daysPerWeek=3.0), "daysPerWeek"),
            (lambda p: p["phases"][0].pop("weekCount"), "weekCount"),
            (lambda p: p["phases"][0].update(note=5), "note"),
            (lambda p: p["phases"][0]["days"][0].update(title=None), "title"),
            (lambda p: p["phases"][0]["days"][0]["exercises"][0].update(sets=True), "sets"),
            (lambda p: p["phases"][0]["days"][0]["exercises"][0].update(repetitions=[12, 8]), "repetitions"),
            (lambda p: p["phases"][0]["days"][0]["exercises"][0].update(holdSeconds=[30, 45]), "holdSeconds"),
        ]
        for change, word in cases:
            with self.subTest(word=word):
                program = lifting_program()
                change(program)
                self.write("programs/strength.json", program)
                self.assert_one_problem_naming("programs/strength.json", word)

    def test_a_running_plan_with_a_wrong_value_is_a_problem(self):
        cases = [
            (lambda p: p.update(goal="ultra"), "goal"),
            (lambda p: p["weeks"][0]["runs"][0].update(type="sprint"), "type"),
            (lambda p: p["weeks"][0]["runs"][0]["steps"][0].update(kind="jog"), "kind"),
            (lambda p: p["weeks"][0]["runs"][0]["steps"][1].update(minutes=10), "amount"),
            (lambda p: p["weeks"][0]["runs"][0]["steps"][1].update(count=2), "repeats"),
        ]
        for change, word in cases:
            with self.subTest(word=word):
                plan = running_plan()
                change(plan)
                self.write("running-plans/plan.json", plan)
                self.assert_one_problem_naming("running-plans/plan.json", word)

    def test_counts_must_match_days_and_runs_a_week(self):
        program = lifting_program()
        program["phases"][0]["days"].pop()
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "days")

        program = lifting_program()
        program["daysPerWeek"] = 8
        program["phases"] = [dict(program["phases"][0], days=program["phases"][0]["days"] * 3)]
        program["phases"][0]["days"] = program["phases"][0]["days"][:8]
        self.write("programs/strength.json", program)
        self.assertTrue(any("1 to 7" in p for p in self.problems()), self.problems())

        (self.repo / "programs/strength.json").unlink()
        plan = running_plan()
        plan["weeks"][1]["runs"].pop()
        self.write("running-plans/plan.json", plan)
        self.assert_one_problem_naming("running-plans/plan.json", "runs")

        plan = running_plan()
        plan["runsPerWeek"] = 1
        plan["weeks"] = [dict(week, runs=week["runs"][:1]) for week in plan["weeks"]]
        self.write("running-plans/plan.json", plan)
        self.assert_one_problem_naming("running-plans/plan.json", "2 to 6")

    def test_a_phase_lasts_1_to_16_weeks_as_in_the_app(self):
        # The app's editor stops at 16 weeks a phase, and the app refuses a file past that (ProgramPhase.maximumWeekCount).
        program = lifting_program()
        program["phases"][0]["weekCount"] = 16
        self.write("programs/strength.json", program)
        self.assertEqual(self.problems(), [])

        program["phases"][0]["weekCount"] = 17
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "16")

    def test_an_unknown_exercise_is_a_problem(self):
        program = lifting_program()
        program["phases"][0]["days"][0]["exercises"][0]["exerciseID"] = "zercher-squat"
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "zercher-squat", "known-exercises.txt")

    def test_an_empty_name_is_a_problem(self):
        program = lifting_program()
        program["name"] = "   "
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "name")

    def test_a_running_plan_under_programs_is_a_problem(self):
        self.write("programs/plan.json", running_plan())
        self.assert_one_problem_naming("programs/plan.json", "running-plans/")

        (self.repo / "programs/plan.json").unlink()
        self.write("testing/running-plans/strength.json", lifting_program())
        self.assert_one_problem_naming("testing/running-plans/strength.json", "programs/")

    def test_a_badly_formed_file_name_is_a_problem(self):
        for name in ["Strength.json", "my_program.json", "a--b.json", "-a.json", "a b.json"]:
            with self.subTest(name=name):
                path = self.repo / "programs" / name
                self.write(f"programs/{name}", lifting_program())
                self.assert_one_problem_naming(f"programs/{name}", "file name")
                path.unlink()

    def test_gitkeep_and_readme_are_allowed_other_files_are_not(self):
        self.write("programs/.gitkeep", b"")
        self.write("running-plans/README.md", b"# notes")
        self.assertEqual(self.problems(), [])

        self.write("programs/strength.txt", b"hello")
        self.assert_one_problem_naming("programs/strength.txt", ".json")
        (self.repo / "programs/strength.txt").unlink()

        self.write("programs/more/strength.json", lifting_program())
        self.assertTrue(any(p.startswith("programs/more") for p in self.problems()), self.problems())

    def test_a_number_a_phone_cannot_hold_is_a_problem(self):
        program = lifting_program()
        program["phases"][0]["days"][0]["exercises"][0]["sets"] = 2**63
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "sets")
        (self.repo / "programs/strength.json").unlink()

        data = json.dumps(running_plan()).replace('"miles": 1.5', '"miles": 1e400', 1).encode()
        self.assertIn(b"1e400", data)
        self.write("running-plans/plan.json", data)
        self.assert_one_problem_naming("running-plans/plan.json", "miles")

    def test_a_broken_character_is_a_problem(self):
        data = json.dumps(lifting_program()).replace('"name": "', '"name": "\\ud800', 1).encode()
        self.write("programs/strength.json", data)
        self.assert_one_problem_naming("programs/strength.json", "character")

    def test_a_day_id_is_used_once_in_the_whole_program(self):
        program = lifting_program()
        program["phases"][1]["days"][0]["id"] = program["phases"][0]["days"][0]["id"]
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "used twice")

    def test_repeats_are_read_like_the_app_reads_them(self):
        plan = running_plan()
        run = plan["weeks"][0]["runs"][0]
        run["steps"][1] = {
            "kind": "repeats", "count": 6,
            "run": {"effort": "hard", "meters": 400},
            "recover": {"effort": "walk", "minutes": 2},
        }
        self.write("running-plans/plan.json", plan)
        self.assertEqual(self.problems(), [])

        for change, word in [
            (lambda step: step["run"].update(minutes=2), "amount"),
            (lambda step: step["recover"].update(pace=5), '"pace"'),
            (lambda step: step.update(effort="easy"), "repeats"),
            (lambda step: step.pop("recover"), "recover"),
            (lambda step: step.update(count=2.5), "count"),
        ]:
            with self.subTest(word=word):
                broken = json.loads(json.dumps(plan))
                change(broken["weeks"][0]["runs"][0]["steps"][1])
                self.write("running-plans/plan.json", broken)
                self.assert_one_problem_naming("running-plans/plan.json", word)

    def test_a_missing_folder_or_list_of_exercises_is_a_problem_not_an_empty_list(self):
        (self.repo / "programs/.gitkeep").unlink(missing_ok=True)
        (self.repo / "programs").rmdir()
        self.write("programs", b"not a folder")
        self.assertTrue(any(p.startswith("programs: ") for p in self.problems()), self.problems())

        (self.repo / "known-exercises.txt").unlink()
        self.assert_one_problem_naming("known-exercises.txt", "missing")

    def test_a_file_at_the_top_of_testing_is_a_problem(self):
        self.write("testing/strength.json", lifting_program())
        self.assert_one_problem_naming("testing/strength.json", "testing/programs/")

    def test_a_number_too_long_to_read_or_weeks_too_many_to_count_is_a_problem(self):
        data = json.dumps(lifting_program()).replace('"daysPerWeek": 3', '"daysPerWeek": ' + "9" * 5000, 1).encode()
        self.write("programs/strength.json", data)
        self.assert_one_problem_naming("programs/strength.json", "JSON")

        program = lifting_program()
        for phase in program["phases"]:
            phase["weekCount"] = 2**63 - 1
        self.write("programs/strength.json", program)
        self.assert_one_problem_naming("programs/strength.json", "weeks")

    def test_a_link_is_a_problem_not_a_crash(self):
        (self.repo / "programs/elsewhere.json").symlink_to("/nowhere/at/all.json")
        self.write("running-plans/broken.json", b"nope")
        problems = self.problems()
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any(p.startswith("programs/elsewhere.json: ") and "link" in p for p in problems), problems)

    def test_a_linked_folder_is_a_problem(self):
        self.write("testing/programs/tryout.json", lifting_program())
        (self.repo / "programs/.gitkeep").unlink(missing_ok=True)
        (self.repo / "programs").rmdir()
        (self.repo / "programs").symlink_to(self.repo / "testing/programs", target_is_directory=True)
        live, _, problems = build_catalog.build(self.repo)
        self.assertTrue(any(p.startswith("programs: ") and "link" in p for p in problems), problems)
        self.assertEqual(live["programs"], [])

    def test_a_run_id_is_used_once_in_the_whole_plan(self):
        plan = running_plan()
        plan["weeks"][1]["runs"][0]["id"] = plan["weeks"][0]["runs"][0]["id"]
        self.write("running-plans/plan.json", plan)
        self.assert_one_problem_naming("running-plans/plan.json", "used twice")

    def test_json_nested_too_deeply_is_a_problem_not_a_crash(self):
        self.write("programs/deep.json", b"[" * 100000 + b"]" * 100000)
        self.assert_one_problem_naming("programs/deep.json", "JSON")

    def test_every_problem_is_named(self):
        self.write("programs/a.json", b"nope")
        self.write("running-plans/b.json", b"nope")
        self.assertEqual(len(self.problems()), 2)


class TheCommand(RepoTestCase):
    def run_script(self, out):
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "build_catalog.py"), str(self.repo), str(out)],
            capture_output=True, text=True,
        )

    def test_a_good_repo_writes_the_site(self):
        previous_umask = os.umask(0o077)
        self.addCleanup(os.umask, previous_umask)
        data = self.write("programs/strength.json", lifting_program())
        self.write("testing/running-plans/plan.json", running_plan())
        out = Path(self.temporary.name) / "site"

        result = self.run_script(out)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((out / "programs/strength.json").read_bytes(), data)
        self.assertTrue((out / "testing/running-plans/plan.json").exists())
        self.assertEqual(json.loads((out / "catalog.json").read_text())["programs"][0]["id"], "strength")
        self.assertEqual(json.loads((out / "testing/catalog.json").read_text())["programs"][0]["id"], "plan")
        self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["repo", "site"], "a staging folder was left behind")
        for folder in [out, out / "programs", out / "testing"]:
            self.assertEqual(folder.stat().st_mode & 0o755, 0o755, f"{folder} cannot be read by everyone")
        for file in [out / "catalog.json", out / "programs/strength.json"]:
            self.assertEqual(file.stat().st_mode & 0o444, 0o444, f"{file} cannot be read by everyone")

    def test_a_place_already_written_is_refused(self):
        out = Path(self.temporary.name) / "site"
        out.mkdir()
        result = self.run_script(out)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(list(out.iterdir()), [])

    def test_any_problem_writes_nothing(self):
        self.write("programs/strength.json", lifting_program())
        self.write("programs/broken.json", b"nope")
        out = Path(self.temporary.name) / "site"

        result = self.run_script(out)

        self.assertEqual(result.returncode, 1)
        self.assertIn("programs/broken.json: ", result.stdout + result.stderr)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
