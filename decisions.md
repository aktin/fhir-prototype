# Decisions

Decisions of the team that the code does not explain by itself. Newest first.

## 2026-12-10: Replace the facts of an encounter on reimport (#21)

**Context**

An encounter can arrive again in a later delivery, for example while the patient is still in the ICU. Inserting
its facts again failed on the primary key of `observation_fact`. The facts of this import must be found again
without touching facts of other sources for the same encounter: the CDA import also writes `provider_id` `@`, and
the resource `id` as `sourcesystem_cd` (#20) does not find a fact whose resource is missing in the new delivery.

**Decision**

- As in the CDA import, a later bundle holds the newest state of an encounter: the old facts of the encounter
  from this import are deleted and the new ones are imported.
- `sourcesystem_cd` is `FHIR` for all facts of the import. It is kept in one constant, `SOURCESYSTEM_CD`, and
  replaces the resource `id` of #20.
- If the encounter of a bundle is already in `encounter_mapping`, its facts with this `sourcesystem_cd` are deleted
  before the new facts are inserted, in the same transaction as the insert, as the P21 script does
  (`ObservationFactTableHandler.delete_data`).
- `I2b2Importer` counts new encounters and updated encounters. An encounter is updated if it was in
  `encounter_mapping` before, even if only another source wrote facts for it.

**Consequences**

- Every delivery must be a complete export of its encounters. A delivery with only the changes since the last one
  deletes data on reimport. The bundles are of type `collection`, which has no processing rules in FHIR (unlike
  `transaction` or `batch`), so a bundle cannot say that it holds only changes. The PDMS can make complete and
  incremental exports: which one is sent is a matter of communication and documentation.
- The resource `id` is no longer stored.

**Open questions**

- Which code should `sourcesystem_cd` have in the end (for example `FHIR`, `CSV2FHIR` or `NUM-RAPID`)?
- Should `upload_id` hold one id per import run?

## 2026-12-10: Mapping per profile with concept and modifier blocks (#52)

**Context**

The mapping was a list of rules with fixed fields. It could not describe modifier rows, and the team agreed on a
format with one object per profile URL, a `concept` block and a `modifiers` block, where a value starting with `@` is
a FHIRPath expression.

**Decision**

- All rules with a concept are converted with the same values. Only RASS and VAS get modifiers, as in the example of
  the team: `fhirVersion`, `answerCode`, `codeVersion` for RASS and `fhirVersion`, `altCode:SNOMED` for VAS.
- Rules without a concept (ZOPA, PEEP, mean airway pressure) are not converted. Their resources stay in `unmapped`.
- An optional `device_category` limits a rule to one category of the linked `DeviceMetric`. Only the pressure
  difference needs it, it is mapped as a setting only.
- A resource without a rule still gets its start and end date in `unmapped`.
- `status`, `open_question` and `note` of the old rules do not fit the format. Their open questions are listed below.

**Open questions**

From the old mapping file:

- Which prefix for SNOMED concepts: `SNOMED:` or another one (ventilation procedure, RASS, FPS-R)?
- ZOPA has no LOINC code, only the DGAI code. Own code such as `ICU:ZOPA`?
- Body temperature at the forehead and in the vagina use the general code `LOINC:8310-5`, so the site of measurement
  is lost. Is a concept per site needed?
- PEEP (`LOINC:76248-4`) and mean airway pressure (`LOINC:76530-5`) come as set and as measured value. Suffix such as
  `:SET` and `:MEAS`, or a modifier? The pressure difference (`LOINC:76154-4`) only comes as set value and would
  follow the same choice.

## 2026-12-09: Fixed values and dates of the facts in observation_fact (#20)

**Context**

`I2b2Importer` writes the facts of a bundle to `observation_fact`. Some required columns have no value in the
FHIR data, and the date columns are `timestamp without time zone`, while the facts are in UTC.

**Decision**

- `provider_id` is `@` for all facts of the import, for now. It is kept in one constant, `PROVIDER_ID`.
- `sourcesystem_cd` is the `id` of the FHIR resource the fact comes from. This is temporary. Replaced by one
  fixed code on 2026-12-10 (#21).
- All dates (`start_date`, `end_date`, `import_date`, `update_date`, `download_date`) are stored as local time
  `Europe/Berlin` without time zone.
- A fact without `start_date` gets the start of its encounter, as in the P21 script.
- Facts with the same patient, encounter, concept and start get `instance_num` 1, 2, ..., as
  `ObservationFactInstanceCounter` in the P21 script. A modifier row gets the `instance_num` of its fact.
- The new encounter is written to `encounter_mapping` only (#19), with `encounter_ide_source` `HIVE` as in the CDA
  import and the `patient_ide_source` and `project_id` of the patient.

**Consequences**

- The CDA import also writes `@` (test fixture of docker-aktin-dwh), so `provider_id` alone does not tell the
  facts of this import from others. #21 can find them by `encounter_num`, because the import creates its own
  encounters.
- A fact whose encounter has no start either fails, and the whole bundle is rolled back.

**Open questions**

- Which value should `provider_id` have in the end?
- Is local time right for the DWH, and does the CDA import store local time too?
- Should `encounter_ide_source` stay `HIVE`?

## 2026-12-09: Patient data goes into facts, not into the dimension tables (#17)

**Context**

The ICU data is new to the DWH, so the import must create patients (#17) and encounters (#19). The CDA import fills
`patient_dimension` and `visit_dimension`. The P21 script and the earlier ICU import `spock-importer` do not: they
only use `patient_mapping` and `encounter_mapping` and store demographic data as facts in `observation_fact`.

**Decision**

- The import does not write `patient_dimension` and `visit_dimension`.
- `patient_mapping` links the two IDs of a patient: `patient_ide`, the pseudonymized hospital patient ID
  (`identifier.value` of the Patient, hashed as in `pseudonym.py`), and `patient_num`, the patient number of the DWH.
- `patient_num` is counted up like `encounter_num`: the next number is the maximum in `patient_mapping` plus 1.
- `project_id` in `patient_mapping` is `RAPID`, not `AKTIN` as in the CDA import.
- The demographic data of the Patient resource is stored as facts in `observation_fact`:
  - sex (`Patient.gender`)
  - birth date (`Patient.birthDate`)
  - the first two digits of the zip code (`Patient.address.postalCode`)

**Consequences**

- Queries and reports that read age or sex from `patient_dimension` do not see the ICU patients.
- The facts of a patient need an encounter, like all facts in `observation_fact`.

**Open questions**

- Which concept codes do the sex, birth date and zip code facts use? The P21 script uses `P21:SEX:<code>`,
  `LOINC:80904-6` (birth year) and `AKTIN:ZIPCODE`; `spock-importer` uses `LOINC:21840-4:<code>` (sex) and
  `LOINC:30525-0` (age).
- Should `patient_ide_source` stay `HIVE` as in the CDA import?
