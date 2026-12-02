import json
import logging
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fhir_prototype.mapping import load_mapping
from fhir_prototype.validation import (
    ConsoleReporter,
    HapiValidator,
    NoValidation,
    ValidationReporter,
    ValidationResult,
    link_messages,
    outcome_result,
    select_resources,
)
from helpers import ENCOUNTER, FIXTURES, PATIENT, make_bundle, make_observation

MAPPED = "https://example.org/StructureDefinition/heartrate"
OTHER = "https://pdms.example.org/StructureDefinition/vendor-specific"
VALIDATION = Path(__file__).parents[1] / "validation"
JAR = VALIDATION / "validator_cli.jar"
FHIR_HOME = VALIDATION / "fhir-home"
PROFILES = VALIDATION / "profiles"


def _types_and_ids(bundle):
    return [(entry["resource"]["resourceType"], entry["resource"]["id"]) for entry in bundle["entry"]]


def test_select_resources_keeps_patient_encounter_and_mapped_profiles():
    bundle = make_bundle(PATIENT, ENCOUNTER, make_observation(id="o1"))

    selected, ignored = select_resources(bundle, {MAPPED})

    assert _types_and_ids(selected) == [("Patient", "p1"), ("Encounter", "e1"), ("Observation", "o1")]
    assert ignored == 0


def test_select_resources_drops_resources_with_other_profiles():
    other = make_observation(id="o2", meta={"profile": [OTHER]})
    bundle = make_bundle(PATIENT, make_observation(id="o1"), other)

    selected, ignored = select_resources(bundle, {MAPPED})

    assert _types_and_ids(selected) == [("Patient", "p1"), ("Observation", "o1")]
    assert ignored == 1


def test_select_resources_drops_resources_without_profile():
    bundle = make_bundle(make_observation(id="o1", meta={}))

    selected, ignored = select_resources(bundle, {MAPPED})

    assert selected["entry"] == []
    assert ignored == 1


def test_select_resources_ignores_profile_version():
    versioned = make_observation(id="o1", meta={"profile": [f"{MAPPED}|2027.0.0-ballot.3"]})

    selected, ignored = select_resources(make_bundle(versioned), {MAPPED})

    assert _types_and_ids(selected) == [("Observation", "o1")]
    assert ignored == 0


def test_select_resources_keeps_resource_if_any_profile_is_mapped():
    both = make_observation(id="o1", meta={"profile": [OTHER, MAPPED]})

    selected, _ = select_resources(make_bundle(both), {MAPPED})

    assert _types_and_ids(selected) == [("Observation", "o1")]


def test_select_resources_does_not_change_the_input_bundle():
    bundle = make_bundle(make_observation(id="o2", meta={"profile": [OTHER]}))

    select_resources(bundle, {MAPPED})

    assert len(bundle["entry"]) == 1


def _issue(severity, text, expression="Bundle.entry[0].resource"):
    return {"severity": severity, "code": "processing", "details": {"text": text}, "expression": [expression]}


def _outcome(*issues):
    return {"resourceType": "OperationOutcome", "issue": list(issues)}


def test_outcome_without_issues_has_no_errors():
    assert (
        outcome_result(*link_messages(make_bundle(PATIENT), {"resourceType": "OperationOutcome"})) == ValidationResult()
    )


def test_outcome_with_only_warnings_and_information_has_no_errors():
    outcome = _outcome(_issue("warning", "unknown code"), _issue("information", "no terminology server"))

    assert outcome_result(*link_messages(make_bundle(PATIENT), outcome)) == ValidationResult()


def test_outcome_result_writes_nothing(caplog):
    caplog.set_level(logging.DEBUG)
    outcome = _outcome(_issue("error", "slice not found"), _issue("warning", "unknown code"))

    outcome_result(*link_messages(make_bundle(PATIENT), outcome))

    assert caplog.records == []


@pytest.mark.parametrize("severity", ["error", "fatal"])
def test_outcome_error_marks_its_resource_as_invalid(severity):
    bundle = make_bundle(PATIENT, make_observation(id="o1"))
    outcome = _outcome(
        _issue("warning", "no performer", "Bundle.entry[1].resource"),
        _issue(severity, "slice not found", "Bundle.entry[1].resource"),
    )

    assert outcome_result(*link_messages(bundle, outcome)) == ValidationResult(
        invalid={bundle["entry"][1]["fullUrl"]: ["Bundle.entry[1].resource: slice not found"]}
    )


def test_outcome_error_without_entry_is_a_bundle_error():
    outcome = _outcome({"severity": "error", "code": "processing", "details": {"text": "no profile"}})

    assert outcome_result(*link_messages(make_bundle(PATIENT), outcome)) == ValidationResult(
        bundle_errors=["no profile"]
    )


def test_no_validation_finds_no_errors():
    assert NoValidation().validate("bundle.json", make_bundle(PATIENT)) == ValidationResult()


URL = "https://example.org/Observation/o1"


def test_console_reporter_writes_one_line_per_message(caplog):
    caplog.set_level(logging.INFO, logger="fhir_prototype.validation")
    error = _issue("error", "slice not found", "Bundle.entry[1].resource/*Observation/o1*/.code")
    warning = _issue("warning", "no performer", "Bundle.entry[1].resource/*Observation/o1*/")
    information = _issue("information", "no terminology server", "Bundle.entry[1].resource")
    fatal = {"severity": "fatal", "code": "exception", "details": {"text": "cannot parse"}}

    ConsoleReporter().report("bundle.json", {URL: [error, warning, information]}, [fatal])

    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.ERROR, f"bundle.json: error {URL} Bundle.entry[1].resource/*Observation/o1*/.code: slice not found"),
        (logging.WARNING, f"bundle.json: warning {URL} Bundle.entry[1].resource/*Observation/o1*/: no performer"),
        (logging.INFO, f"bundle.json: information {URL} Bundle.entry[1].resource: no terminology server"),
        (logging.ERROR, "bundle.json: fatal bundle: cannot parse"),
    ]


def test_console_reporter_hides_information_by_default(caplog):
    information = _issue("information", "no terminology server")

    ConsoleReporter().report("bundle.json", {URL: [information]}, [])

    assert caplog.records == []


class RecordingReporter(ValidationReporter):
    def __init__(self):
        self.calls = []

    def report(self, name, by_full_url, bundle_messages):
        self.calls.append((name, by_full_url, bundle_messages))


class FakeValidatorRun:
    """Stands in for subprocess.run: records the command and writes the given OperationOutcome."""

    def __init__(self, outcome, returncode=0):
        self.outcome = outcome
        self.returncode = returncode
        self.command = None
        self.bundle = None
        self.kwargs = None

    def __call__(self, command, **kwargs):
        self.command = [str(part) for part in command]
        self.kwargs = kwargs
        self.bundle = json.loads(Path(self.command[4]).read_text(encoding="utf-8"))
        if self.outcome is not None:
            output = Path(self.command[self.command.index("-output") + 1])
            output.write_text(json.dumps(self.outcome), encoding="utf-8")
        return subprocess.CompletedProcess(command, self.returncode, stdout="", stderr="java.lang.OutOfMemoryError")


@pytest.fixture
def make_validator(tmp_path, monkeypatch):
    def make(outcome, returncode=0, **options):
        fake = FakeValidatorRun(outcome, returncode)
        monkeypatch.setattr(subprocess, "run", fake)
        jar = tmp_path / "validator_cli.jar"
        jar.touch()
        validator = HapiValidator(
            profiles={MAPPED},
            java=sys.executable,
            jar=jar,
            ig=tmp_path / "profiles",
            fhir_home=tmp_path / "fhir-home",
            **options,
        )
        return validator, fake

    return make


def test_hapi_validator_reports_all_messages_of_the_outcome(make_validator):
    reporter = RecordingReporter()
    error = _issue("error", "slice not found", "Bundle.entry[1].resource")
    information = _issue("information", "no terminology server", "Bundle.entry[0].resource")
    bundle_error = {"severity": "error", "code": "processing", "details": {"text": "no profile"}}
    validator, _ = make_validator(_outcome(error, information, bundle_error), reporter=reporter)
    bundle = make_bundle(PATIENT, make_observation(id="o1"))

    validator.validate("bundle.json", bundle)

    assert reporter.calls == [
        (
            "bundle.json",
            {bundle["entry"][1]["fullUrl"]: [error], bundle["entry"][0]["fullUrl"]: [information]},
            [bundle_error],
        )
    ]


def test_hapi_validator_reports_to_the_console_by_default(make_validator):
    validator, _ = make_validator(_outcome())

    assert isinstance(validator.reporter, ConsoleReporter)


def test_hapi_validator_without_issues_finds_no_errors(make_validator):
    validator, _ = make_validator(_outcome())

    assert validator.validate("bundle.json", make_bundle(PATIENT)) == ValidationResult()


def test_hapi_validator_with_only_warnings_finds_no_errors(make_validator):
    validator, _ = make_validator(_outcome(_issue("warning", "unknown code")))

    assert validator.validate("bundle.json", make_bundle(PATIENT)) == ValidationResult()


def test_hapi_validator_with_error_marks_the_resource_as_invalid(make_validator):
    validator, _ = make_validator(_outcome(_issue("error", "slice not found")), returncode=1)
    bundle = make_bundle(PATIENT)

    assert validator.validate("bundle.json", bundle) == ValidationResult(
        invalid={bundle["entry"][0]["fullUrl"]: ["Bundle.entry[0].resource: slice not found"]}
    )


def test_hapi_validator_links_errors_to_the_selected_bundle(make_validator):
    # The validator only sees Patient and o1, so entry[1] in its outcome is o1 and not o2.
    validator, _ = make_validator(_outcome(_issue("error", "slice not found", "Bundle.entry[1].resource")))
    o1 = make_observation(id="o1")
    bundle = make_bundle(PATIENT, make_observation(id="o2", meta={"profile": [OTHER]}), o1)

    result = validator.validate("bundle.json", bundle)

    assert list(result.invalid) == [bundle["entry"][2]["fullUrl"]]


def test_hapi_validator_calls_validator_for_r4_offline(make_validator, tmp_path):
    validator, fake = make_validator(_outcome())

    validator.validate("bundle.json", make_bundle(PATIENT))

    assert fake.command[:4] == [
        sys.executable,
        f"-Duser.home={tmp_path / 'fhir-home'}",
        "-jar",
        str(tmp_path / "validator_cli.jar"),
    ]
    options = fake.command[5:]
    assert options[options.index("-version") + 1] == "4.0.1"
    assert options[options.index("-ig") + 1] == str(tmp_path / "profiles")
    assert options[options.index("-tx") + 1] == "n/a"


def test_hapi_validator_passes_only_selected_resources(make_validator, caplog):
    caplog.set_level(logging.INFO, logger="fhir_prototype.validation")
    validator, fake = make_validator(_outcome())
    other = make_observation(id="o2", meta={"profile": [OTHER]})

    validator.validate("bundle.json", make_bundle(PATIENT, ENCOUNTER, make_observation(id="o1"), other))

    assert _types_and_ids(fake.bundle) == [("Patient", "p1"), ("Encounter", "e1"), ("Observation", "o1")]
    assert "Ignored 1 resources with a profile outside the mapping" in caplog.messages


def test_hapi_validator_passes_timeout_to_the_validator_run(make_validator):
    validator, fake = make_validator(_outcome(), timeout=42)

    validator.validate("bundle.json", make_bundle(PATIENT))

    assert fake.kwargs["timeout"] == 42


def test_hapi_validator_raises_if_validator_writes_no_outcome(make_validator):
    validator, _ = make_validator(None, returncode=2)

    with pytest.raises(RuntimeError, match="OutOfMemoryError"):
        validator.validate("bundle.json", make_bundle(PATIENT))


def test_hapi_validator_raises_if_java_is_missing(tmp_path):
    jar = tmp_path / "validator_cli.jar"
    jar.touch()

    with pytest.raises(FileNotFoundError, match="no-such-java"):
        HapiValidator(profiles=set(), java="no-such-java", jar=jar, ig=tmp_path, fhir_home=tmp_path)


def test_hapi_validator_raises_if_jar_is_missing(tmp_path):
    with pytest.raises(FileNotFoundError, match="validator_cli.jar"):
        HapiValidator(
            profiles=set(), java=sys.executable, jar=tmp_path / "validator_cli.jar", ig=tmp_path, fhir_home=tmp_path
        )


@pytest.mark.skipif(
    shutil.which("java") is None or not JAR.is_file() or not FHIR_HOME.is_dir() or not PROFILES.is_dir(),
    reason="needs Java, validation/validator_cli.jar, validation/fhir-home and validation/profiles",
)
def test_hapi_validator_runs_real_validator_on_bundle_min():
    validator = HapiValidator(
        profiles={entry["profile"] for entry in load_mapping()},
        java="java",
        jar=JAR,
        ig=PROFILES,
        fhir_home=FHIR_HOME,
    )
    bundle = json.loads((FIXTURES / "bundle_min.json").read_text(encoding="utf-8"))

    result = validator.validate("bundle.json", bundle)

    # bundle_min.json does not match the ballot.3 profiles yet (see the issue), only observations have errors.
    observations = {e["fullUrl"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Observation"}
    assert result.invalid
    assert set(result.invalid) <= observations
    assert result.bundle_errors == []


def _located(severity, text, location):
    return {"severity": severity, "code": "processing", "details": {"text": text}, "location": [location]}


def _linked_bundle():
    return make_bundle(PATIENT, make_observation(id="o1"), make_observation(id="o2"))


@pytest.mark.parametrize(
    "expression",
    [
        "Bundle.entry[1].resource",
        "Bundle.entry[1].resource/*Observation/o1*/.value.ofType(integer)",
        "Bundle.entry[1].fullUrl",
    ],
)
def test_link_messages_links_message_to_full_url_of_entry(expression):
    bundle = _linked_bundle()
    issue = _issue("error", "wrong value type", expression)

    by_full_url, bundle_messages = link_messages(bundle, _outcome(issue))

    assert by_full_url == {bundle["entry"][1]["fullUrl"]: [issue]}
    assert bundle_messages == []


def test_link_messages_keeps_several_messages_of_one_entry_in_order():
    bundle = _linked_bundle()
    first = _issue("error", "status missing", "Bundle.entry[2].resource/*Observation/o2*/")
    second = _issue("warning", "no performer", "Bundle.entry[2].resource/*Observation/o2*/")
    other = _issue("information", "no terminology server", "Bundle.entry[0].resource")

    by_full_url, _ = link_messages(bundle, _outcome(first, other, second))

    assert by_full_url == {
        bundle["entry"][2]["fullUrl"]: [first, second],
        bundle["entry"][0]["fullUrl"]: [other],
    }


@pytest.mark.parametrize("expression", ["Bundle", "Bundle.type"])
def test_link_messages_keeps_message_without_entry_as_bundle_message(expression):
    issue = _issue("error", "bundle type not allowed", expression)

    by_full_url, bundle_messages = link_messages(_linked_bundle(), _outcome(issue))

    assert by_full_url == {}
    assert bundle_messages == [issue]


def test_link_messages_uses_location_if_expression_is_missing():
    bundle = _linked_bundle()
    issue = _located("error", "status missing", "Bundle.entry[2].resource")

    by_full_url, bundle_messages = link_messages(bundle, _outcome(issue))

    assert by_full_url == {bundle["entry"][2]["fullUrl"]: [issue]}
    assert bundle_messages == []


def test_link_messages_keeps_message_without_path_as_bundle_message():
    issue = {"severity": "fatal", "code": "exception", "details": {"text": "validator crashed"}}

    by_full_url, bundle_messages = link_messages(_linked_bundle(), _outcome(issue))

    assert by_full_url == {}
    assert bundle_messages == [issue]


def test_link_messages_of_outcome_without_issues_is_empty():
    assert link_messages(_linked_bundle(), {"resourceType": "OperationOutcome"}) == ({}, [])


def test_link_messages_keeps_message_of_entry_without_full_url_as_bundle_message():
    bundle = _linked_bundle()
    del bundle["entry"][1]["fullUrl"]
    issue = _issue("error", "status missing", "Bundle.entry[1].resource")

    by_full_url, bundle_messages = link_messages(bundle, _outcome(issue))

    assert by_full_url == {}
    assert bundle_messages == [issue]
