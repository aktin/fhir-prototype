import json
import re
import zipfile
from pathlib import Path

import pytest

from fhir_prototype.bundle import bundle_loader
from fhir_prototype.bundle.bundle_loader import load_bundle, load_zip
from fhir_prototype.bundle.errors import InvalidBundleError
from helpers import FIXTURES, PATIENT, make_bundle, write_zip


def test_loads_bundle_from_file() -> None:
  bundle = load_bundle(FIXTURES / "bundle_min.json")

  assert bundle["resourceType"] == "Bundle"
  assert bundle["type"] == "collection"
  assert len(bundle["entry"]) == 68


def test_rejects_json_that_is_not_a_bundle(tmp_path: Path) -> None:
  path = tmp_path / "patient.json"
  path.write_text(json.dumps({"resourceType": "Patient", "id": "p1"}))

  with pytest.raises(InvalidBundleError, match="Bundle"):
    load_bundle(path)


def test_rejects_malformed_json(tmp_path: Path) -> None:
  path = tmp_path / "broken.json"
  path.write_text('{"resourceType": "Bundle", ')

  with pytest.raises(InvalidBundleError, match=f"{re.escape(str(path))}.*JSON"):
    load_bundle(path)


def test_load_zip_returns_bundles_sorted_by_file_name(tmp_path: Path) -> None:
  names = ["bundle_max_2.json", "bundle_min.json", "bundle_max_1.json"]
  entries = {name: (FIXTURES / name).read_text(encoding="utf-8") for name in names}
  path = write_zip(tmp_path / "delivery.zip", entries)

  bundles = load_zip(path)

  assert list(bundles) == sorted(names)
  assert bundles == {name: load_bundle(FIXTURES / name) for name in names}


def test_load_zip_ignores_entries_in_subfolders(tmp_path: Path) -> None:
  text = (FIXTURES / "bundle_min.json").read_text(encoding="utf-8")
  path = write_zip(
    tmp_path / "delivery.zip",
    {
      "bundle_min.json": text,
      "__MACOSX/._bundle_min.json": "not json at all",
      "nested/other.json": json.dumps(make_bundle(PATIENT)),
    },
  )

  bundles = load_zip(path)

  assert bundles == {"bundle_min.json": load_bundle(FIXTURES / "bundle_min.json")}


def test_load_zip_ignores_entries_that_are_not_json(tmp_path: Path) -> None:
  text = (FIXTURES / "bundle_min.json").read_text(encoding="utf-8")
  path = write_zip(
    tmp_path / "delivery.zip",
    {
      "README.txt": "Delivery from CSV2FHIR",
      "bundle_min.json": text,
      "notes.md": "# Notes",
      "upper.JSON": json.dumps(make_bundle(PATIENT)),
    },
  )

  bundles = load_zip(path)

  assert len(bundles) == 2
  assert bundles == {"bundle_min.json": load_bundle(FIXTURES / "bundle_min.json"), "upper.JSON": make_bundle(PATIENT)}


def test_load_zip_rejects_file_that_is_not_a_zip(tmp_path: Path) -> None:
  path = tmp_path / "delivery.zip"
  path.write_text("not a zip")

  with pytest.raises(InvalidBundleError, match=f"{re.escape(str(path))}.*not a ZIP"):
    load_zip(path)


def test_load_zip_rejects_zip_without_json(tmp_path: Path) -> None:
  path = write_zip(tmp_path / "delivery.zip", {"README.txt": "Delivery from CSV2FHIR"})

  with pytest.raises(InvalidBundleError, match="no JSON"):
    load_zip(path)


def test_load_zip_skips_malformed_json_with_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  entries = {name: (FIXTURES / name).read_text(encoding="utf-8") for name in ["bundle_min.json", "bundle_max_1.json"]}
  entries["broken.json"] = '{"resourceType": "Bundle", '
  path = write_zip(tmp_path / "delivery.zip", entries)

  bundles = load_zip(path)

  assert bundles == {name: load_bundle(FIXTURES / name) for name in ["bundle_max_1.json", "bundle_min.json"]}
  assert len(caplog.records) == 1
  assert re.search(r"delivery\.zip:broken\.json.*JSON", caplog.records[0].getMessage())


def test_load_zip_skips_json_that_is_not_a_bundle(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  text = (FIXTURES / "bundle_min.json").read_text(encoding="utf-8")
  path = write_zip(tmp_path / "delivery.zip", {"bundle_min.json": text, "patient.json": json.dumps(PATIENT)})

  bundles = load_zip(path)

  assert bundles == {"bundle_min.json": load_bundle(FIXTURES / "bundle_min.json")}
  assert len(caplog.records) == 1
  assert re.search(r"delivery\.zip:patient\.json.*Bundle", caplog.records[0].getMessage())


def test_load_zip_rejects_zip_without_valid_bundle(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  path = write_zip(
    tmp_path / "delivery.zip",
    {"broken.json": '{"resourceType": "Bundle", ', "patient.json": json.dumps(PATIENT)},
  )

  with (
    pytest.raises(InvalidBundleError, match=r"delivery\.zip contains no valid bundles"),
  ):
    load_zip(path)

  assert len(caplog.records) == 2


def test_load_zip_names_entry_that_is_not_utf8(tmp_path: Path) -> None:
  path = write_zip(tmp_path / "delivery.zip", {"bad.json": b"\xff"})

  with pytest.raises(InvalidBundleError, match=r"delivery\.zip:bad\.json could not be read"):
    load_zip(path)


def test_load_zip_names_entry_with_crc_mismatch(tmp_path: Path) -> None:
  content = json.dumps(make_bundle(PATIENT)).encode("utf-8")
  path = tmp_path / "delivery.zip"
  with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as archive:
    archive.writestr("bundle.json", content)

  data = bytearray(path.read_bytes())
  data[data.index(content)] ^= 0x01
  path.write_bytes(bytes(data))

  with pytest.raises(InvalidBundleError, match=r"delivery\.zip:bundle\.json could not be read"):
    load_zip(path)


def test_load_bundle_names_file_that_is_not_utf8(tmp_path: Path) -> None:
  path = tmp_path / "bad.json"
  path.write_bytes(b"\xff")

  with pytest.raises(InvalidBundleError, match=re.escape(str(path))):
    load_bundle(path)


def test_load_bundle_accepts_utf8_bom(tmp_path: Path) -> None:
  path = tmp_path / "bom.json"
  path.write_text("\ufeff" + json.dumps(make_bundle(PATIENT)), encoding="utf-8")

  assert load_bundle(path) == make_bundle(PATIENT)


def test_load_zip_accepts_utf8_bom(tmp_path: Path) -> None:
  path = write_zip(tmp_path / "delivery.zip", {"bom.json": "\ufeff" + json.dumps(make_bundle(PATIENT))})

  assert load_zip(path) == {"bom.json": make_bundle(PATIENT)}


def test_load_zip_rejects_duplicate_entry_names(tmp_path: Path) -> None:
  path = tmp_path / "delivery.zip"
  with zipfile.ZipFile(path, "w") as archive:
    archive.writestr("bundle.json", json.dumps(make_bundle(PATIENT)))
    with pytest.warns(UserWarning, match="Duplicate name"):
      archive.writestr("bundle.json", json.dumps(make_bundle(PATIENT)))

  with pytest.raises(InvalidBundleError, match=r"delivery\.zip.*duplicate.*bundle\.json"):
    load_zip(path)


def test_load_zip_rejects_entry_names_that_differ_only_in_case(tmp_path: Path) -> None:
  bundle = json.dumps(make_bundle(PATIENT))
  path = write_zip(tmp_path / "delivery.zip", {"a.json": bundle, "A.JSON": bundle, "b.json": bundle})

  with pytest.raises(InvalidBundleError, match=r"delivery\.zip.*duplicate.*A\.JSON, a\.json"):
    load_zip(path)


def test_load_zip_skips_entry_above_size_limit_with_warning(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
  small = json.dumps(make_bundle(PATIENT))
  monkeypatch.setattr(bundle_loader, "MAX_ENTRY_BYTES", len(small))
  path = write_zip(tmp_path / "delivery.zip", {"small.json": small, "big.json": small + " "})

  bundles = load_zip(path)

  assert list(bundles) == ["small.json"]
  assert len(caplog.records) == 1
  assert re.search(r"delivery\.zip:big\.json.*size limit", caplog.records[0].getMessage())


def test_load_zip_does_not_read_past_a_forged_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.setattr(bundle_loader, "MAX_ENTRY_BYTES", 1000)
  content = json.dumps(make_bundle(PATIENT)) + " " * 10_000
  path = tmp_path / "delivery.zip"
  with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("bundle.json", content)

  # Forge the uncompressed size in the central directory, which zipfile uses as ZipInfo.file_size.
  data = bytearray(path.read_bytes())
  size_offset = data.index(b"PK\x01\x02") + 24
  data[size_offset : size_offset + 4] = (100).to_bytes(4, "little")
  path.write_bytes(bytes(data))
  with zipfile.ZipFile(path) as archive:
    assert archive.getinfo("bundle.json").file_size == 100

  with pytest.raises(InvalidBundleError, match=r"delivery\.zip:bundle\.json could not be read"):
    load_zip(path)


def test_load_zip_raises_file_not_found_for_missing_archive(tmp_path: Path) -> None:
  with pytest.raises(FileNotFoundError):
    load_zip(tmp_path / "missing.zip")
