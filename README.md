# fhir-prototype

[![Verify](https://github.com/aktin/fhir-prototype/actions/workflows/verify.yml/badge.svg)](https://github.com/aktin/fhir-prototype/actions/workflows/verify.yml)
[![CodeQL](https://github.com/aktin/fhir-prototype/actions/workflows/scan-codeql.yml/badge.svg)](https://github.com/aktin/fhir-prototype/actions/workflows/scan-codeql.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](./LICENSE)

Python prototype for importing FHIR bundles into the AKTIN i2b2 data warehouse.
The goal is a working end-to-end pipeline first. Once it is stable, the logic
will be ported to `aktin/dwh-import`.

## Pipeline

1. ✅ Load a FHIR bundle (JSON) and build pandas DataFrames (patients, encounters)
2. ⏳ Process and validate the DataFrames. Date and time conversion is done, checks before import are still open
3. ⏳ Map the DataFrames to i2b2 observation facts. The mechanics are done, some concepts in the mapping table are
   provisional or still open
4. Import the facts into i2b2

## Stack

uv-managed Python package (src layout), ruff for linting and formatting, mypy, pytest with coverage, lefthook with shared hooks from aktin-github-scripts, and a hardened GitHub Actions pipeline (CI, CodeQL, dependency review).

## Getting started

Prerequisites: [uv](https://docs.astral.sh/uv/) on PATH (it installs the interpreter pinned in `.python-version`). The shared git hooks need `python3`, `gitleaks`, `actionlint`, `hadolint` and `shellcheck` on PATH. A missing tool fails the commit. actionlint, hadolint and shellcheck are only called when a workflow file, Dockerfile or shell script is staged.

```sh
uv sync                  # deps + venv
uv run pytest            # unit tests with coverage
uv run mypy              # type check
uv run ruff check .      # lint
uv run ruff format .     # format
uv build                 # sdist + wheel
uv run lefthook install  # git hooks (one-time)
```

The coverage report lands in `htmlcov/index.html`.

Commits must follow [Conventional Commits](https://www.conventionalcommits.org), enforced by the commit-msg hook:

```
<type>(<optional scope>): <subject>
```

Allowed types are `build chore ci docs feat fix perf refactor revert style test`, the subject starts lowercase and has no trailing period, every line of the message stays at most 100 characters.

## Run

Run steps 1 to 3 for all bundles of one ZIP file and write the result as CSV.
The test fixtures can be packed into a ZIP like this:

```bash
uv run python -m zipfile -c delivery.zip tests/fixtures/*.json
```

Then run the pipeline:

```bash
uv run python -c "from fhir_prototype.importer import CsvImporter; from fhir_prototype.pipeline import run; run('delivery.zip', CsvImporter('output'))"
```

The first argument is the ZIP file, the second is the output folder. It is
created if it does not exist and then contains one subfolder per JSON file in
the ZIP (for example `output/bundle_min/`) with four files:

| File             | Content                                                            |
|------------------|--------------------------------------------------------------------|
| `patients.csv`   | one row per patient in the bundle                                  |
| `encounters.csv` | one row per encounter in the bundle                                |
| `facts.csv`      | rows that have an i2b2 concept and can be imported                 |
| `unmapped.csv`   | resources that are not imported, with the reason, see [Rejected resources](#rejected-resources) |

Bundles that cannot be processed are skipped with a warning. This includes JSON
files larger than 100 MB when uncompressed. A ZIP with two JSON files of the same
name, case ignored (for example `a.json` and `A.JSON`), is rejected as a whole.

### Import into the DWH

`fhir-import` imports all bundles of a ZIP file into `observation_fact` of the
DWH. It creates the patients and encounters that are not there yet. The database
and the pseudonymization settings come from a `.env` file (see `.env.example`
and [Test database](#test-database)):

```bash
uv run fhir-import delivery.zip                    # uses .env of the current folder
uv run fhir-import delivery.zip --env other.env    # uses another settings file
uv run fhir-import --help
```

At the end, the command prints a summary to stdout: bundles in the ZIP, imported and
skipped bundles, removed invalid resources, unmapped rows, new patients, new and updated
encounters and written facts.
Warnings about skipped bundles are printed to the terminal. The exit code is 0
on success, 2 if the ZIP file or the `.env` file is missing or invalid, and 1 if
no bundle could be imported or a database error occurs.

The command does not validate the bundles yet. If an encounter was imported
before, its facts from this import are replaced by the facts of the new bundle,
facts of other sources stay. Every delivery must therefore be a complete
export of its encounters, not only the changes since the last one (see `decisions.md`).

## Offline validation

The HL7 FHIR validator checks resources against their profiles on the local machine.
It needs network access only once, to fill its package cache.

Download the validator (tested with version 7.0.6 and Java 25):

```bash
mkdir -p validation
curl -L -o validation/validator_cli.jar https://github.com/hapifhir/org.hl7.fhir.core/releases/download/7.0.6/validator_cli.jar
```

Validate one RASS and one NRS observation:

```bash
java -Duser.home="$PWD/validation/fhir-home" -jar validation/validator_cli.jar \
  tests/fixtures/observation_rass.json tests/fixtures/observation_nrs.json \
  -version 4.0.1 \
  -ig de.medizininformatikinitiative.kerndatensatz.icu#2027.0.0-ballot.3 \
  -tx n/a
```

The first run downloads the package given with `-ig`, its dependencies and the FHIR base packages into
`validation/fhir-home/` (about 1.2 GB, ignored by git). The validator does not read `validation/packages.txt`. This file
only lists the resulting packages, so that you can compare your cache with it (see below).
Later runs work without network. To check this, turn off the network and run the command again. Offline, the validator prints `Error fetching ...` for `hl7.terminology` and `hl7.fhir.uv.extensions`. It then uses
the cached packages, so these messages can be ignored.

- `-Duser.home` keeps the package cache in the repository instead of `~/.fhir`.
- `-tx n/a` turns off the terminology server, so codes are not checked against value sets. We have no SNOMED CT licence.
- `2027.0.0-ballot.3` is the only published version of the MII ICU module that contains the score profiles of the
  fixtures.
- Loading takes about 40 seconds and about 1 GB of memory.

Expected result: RASS passes. NRS fails with slicing errors on `Observation.code.coding`, which come from the profile,
not from the data.

To compare your package cache with the list:

```bash
diff validation/packages.txt <(ls validation/fhir-home/.fhir/packages | grep -v '^packages.ini$' | sort)
```

### Minimal profile folder

Most of the package cache is never used, because we only validate the profiles in `icu_mapping.json`. This command
reads the profile URLs from the mapping and collects them from the filled package cache, together with their parent
profiles, extensions, value sets and code systems:

```bash
uv run python -m fhir_prototype.validation.profile_set
```

It writes the resources as JSON files into `validation/profiles/` (about 5 MB, ignored by git) and lists the mapping
profiles that are not in the MII ICU release, and the referenced resources that are in none of the packages.

Validate with the folder instead of the ICU package:

```bash
java -Duser.home="$PWD/validation/fhir-home" -jar validation/validator_cli.jar \
  tests/fixtures/observation_rass.json tests/fixtures/observation_nrs.json \
  -version 4.0.1 \
  -ig validation/profiles \
  -tx n/a
```

The result is the same as with the ICU package. With `-version 4.0.1` the validator still loads the FHIR core,
terminology and extension packages on its own, so the package cache must keep them. They are listed in
`VALIDATOR_PACKAGES` in `src/fhir_prototype/validation/profile_set.py` (about 300 MB). A machine that only validates needs these
packages and the folder, not the whole cache.

### Validate bundles in the pipeline

`HapiValidator` in `src/fhir_prototype/validation/validator.py` runs the validator for each bundle. It needs Java, the jar, the
filled package cache and the minimal profile folder from the steps above:

```bash
uv run python -c "
from pathlib import Path
from fhir_prototype.importer import CsvImporter
from fhir_prototype.mapping.mapping import load_mapping
from fhir_prototype.pipeline import run
from fhir_prototype.validation.validator import HapiValidator

validator = HapiValidator(
    profiles=set(load_mapping()),
    java='java',
    jar=Path('validation/validator_cli.jar'),
    ig=Path('validation/profiles'),
    fhir_home=Path.cwd() / 'validation/fhir-home',
)
run('delivery.zip', CsvImporter('output'), validator)
"
```

- Only the Patient, the Encounter and the resources whose `meta.profile` is in the mapping are validated. Other
  resources are left out and logged as ignored. Patient and Encounter are validated against FHIR R4 core.
- A resource is invalid if the validator reports at least one issue with severity `fatal` or `error` for it. Invalid
  resources are dropped from the bundle with one warning each, the rest of the bundle is imported. Codes that cannot be
  checked without a terminology server, for example SNOMED CT, only give warnings or information messages.
- The messages are written by a `ValidationReporter`, by default `ConsoleReporter`. It writes one log line per message
  with bundle name, severity, `fullUrl` (or `bundle`), path and text. Errors are logged with level ERROR, warnings with
  WARNING and information messages with INFO, so information messages are hidden unless the log level is lowered.
- The whole bundle is skipped with a warning if the Patient or the Encounter is invalid, or if there is an error that
  belongs to no resource.
- The constructor raises `FileNotFoundError` if Java or the jar cannot be found.
- One bundle takes about 15 to 20 seconds, most of it for starting Java and loading the packages.

Expected result: many Observations in `tests/fixtures/` are invalid against `2027.0.0-ballot.3` and are dropped. For
`bundle_min.json` 36 of 60 Observations are dropped and 21 of 51 facts are left. The integration test
in `tests/test_validation.py` runs the validator on `bundle_min.json` and is skipped if Java, the jar, the package
cache or the profile folder is missing.

## Mapping

`src/fhir_prototype/mapping/icu_mapping.json` is the single source of truth for step 3.
Only resources whose profile is described there become facts. The code knows
no profiles, so supporting a new profile means adding an entry to this file,
not changing Python.

The file is an object keyed by profile URL. Each entry describes the rows of
`observation_fact` that one resource of this profile turns into:

```json
{
  "https://www.medizininformatik-initiative.de/fhir/ext/modul-icu/StructureDefinition/mii-pr-icu-score-rass": {
    "concept": {
      "concept_cd": "SNOMED:1345050000",
      "valtype_cd": "N",
      "nval_num": "@valueCodeableConcept.text",
      "start_date": "@effectivePeriod.start | effectiveDateTime",
      "end_date": "@effectivePeriod.end"
    },
    "modifiers": {
      "fhirVersion": {
        "valtype_cd": "T",
        "tval_char": "4.0.1"
      },
      "answerCode": {
        "valtype_cd": "T",
        "tval_char": "@'LOINC:' + valueCodeableConcept.coding.where(system = 'http://loinc.org').code"
      }
    }
  }
}
```

- `concept` describes the main row (`modifier_cd` `@`).
- Each entry in `modifiers` adds one row. Its key becomes the `modifier_cd`.
  Modifier rows share resource, patient, encounter, concept and times with the
  main row.
- Keys inside `concept` and the modifiers are column names of
  `observation_fact`: `concept_cd`, `valtype_cd`, `tval_char`, `nval_num`,
  `units_cd`, `start_date`, `end_date`. `expected_unit` in `concept` is a check,
  not a column (see below).
- A value starting with `@` is a FHIRPath expression evaluated on the resource.
  The first result is used. Any other value is taken as a constant.
- A modifier whose expression finds nothing produces no row.
- An optional `device_category` (`setting` or `measurement`) next to `concept`
  limits the entry to resources whose linked `DeviceMetric` has this category.
  Resources of another category have no entry.

### Rejected resources

A resource lands in `unmapped.csv` with one of these reasons, and none of its
rows is imported:

| Reason | When |
|---|---|
| `no concept in mapping` | its profile has no entry in the mapping |
| `no numeric value` | `valtype_cd` is `N`, but `nval_num` is empty or not a number |
| `unit differs from expected_unit` | `units_cd` does not match `expected_unit` |

Resources with status `entered-in-error`, `cancelled` or `not-done` are skipped.

## Test data

All files in `tests/fixtures/` are **synthetic**. They contain no real
patient data. Each bundle holds one patient with one ICU encounter and
observations based on the MII ICU module and ISiK profiles.

| File                | Content                                              |
|---------------------|------------------------------------------------------|
| `bundle_min.json`   | 68 resources, minimal example                        |
| `bundle_max_1.json` | 248 resources, finished encounter                    |
| `bundle_max_2.json` | 248 resources, ongoing encounter, spans a DST change |
| `observation_rass.json` | RASS observation from `bundle_min.json`, for validation |
| `observation_nrs.json`  | NRS observation from `bundle_min.json`, for validation  |

Do not add real patient data to this repository.

## Test database

For the import into i2b2 we develop and test against the database of the
[AKTIN DWH Docker](https://github.com/aktin/docker-aktin-dwh). Its
`compose.yml` does not publish the Postgres port, so `dev/compose.override.yml`
publishes port 5432 on `127.0.0.1` only. Port 5432 on the host must be free.

Start the database, from `src/build` of a docker-aktin-dwh checkout
(`FHIR_PROTOTYPE` is the path to this repository):

```sh
docker compose -f compose.yml -f "$FHIR_PROTOTYPE/dev/compose.override.yml" up -d database
docker compose ps database   # wait until it is healthy, about 1-2 minutes on the first start
```

The importer only needs the database, WildFly and httpd are not started.

Connect as the DWH importer does: database `i2b2`, schema `i2b2crcdata`, user
`i2b2crcdata`. The password is set in `src/build/database/sql/i2b2_init.sql`
of docker-aktin-dwh. Put it only into your local `.env` (see `.env.example`),
never into the repository.

```sh
psql -h 127.0.0.1 -U i2b2crcdata -d i2b2
```

Reset the database to a clean state. `down -v` removes all volumes of the
DWH, the database is created again on the next start:

```sh
docker compose -f compose.yml -f "$FHIR_PROTOTYPE/dev/compose.override.yml" down -v
```

Only use synthetic data or the test data of the DWH, never real patient data.

## Repository settings

The repository follows the python starter of [aktin-github-scripts](https://github.com/aktin/aktin-github-scripts) and uses the settings profile `prototype.json`. To apply it again, run from the root of aktin-github-scripts:

```sh
repo-settings/apply.sh aktin/fhir-prototype repo-settings/prototype.json
```

GitHub asks the code owners in `.github/CODEOWNERS` for a review of every pull request into `main`. The merge does not wait for it.

## How the infra works

| Component | What it does |
| --- | --- |
| uv | Package and environment manager, single lockfile |
| ruff | Owns linting and formatting |
| mypy | Type checks `src` and `tests` in strict mode |
| pytest + coverage | Unit tests with a coverage report |
| Pinned Python | Interpreter version fixed in `.python-version`, floor in `requires-python` |
| lefthook | All hooks come from [aktin-github-scripts](https://github.com/aktin/aktin-github-scripts#git-hooks), see `lefthook.yml`. pre-commit formats and lints staged Python files, scans for secrets with gitleaks, lints staged workflows, Dockerfiles and shell scripts and rejects data files and large files, commit-msg enforces Conventional Commits and rejects oversized commits, pre-push runs `uv run mypy`, `uv run pytest` and `uv build` |
| GitHub workflows and rules | Checks on pull requests, CodeQL, dependency review, Dependabot and the ruleset on `main`. Details in [.github/workflows/README.md](.github/workflows/README.md) |

## Project structure

```
src/fhir_prototype/  the package: cli, pipeline, settings, importer (Importer, CsvImporter)
  bundle/            read the ZIP, index the bundle, tables of patients and encounters, dates
  mapping/           icu_mapping.json and the translation of resources into facts
  validation/        HAPI validator and the profile set it validates against
  i2b2/              database, patient, encounter, observation_fact, pseudonym, I2b2Importer
tests/               pytest suite
validation/          validator cache and profiles, see Offline validation
dev/                 compose override for the test database
.github/workflows/   verify, CodeQL, dependency review, described in the README there
```

## License

Apache-2.0. See [LICENSE](./LICENSE) and [NOTICE](./NOTICE).
