# Decisions

Decisions of the team that the code does not explain by itself. Newest first.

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
