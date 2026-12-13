"""Exercise the Office reader with small, in-memory fixtures and tiny budgets."""
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipExtFile, ZipFile

import pytest

from app.connectors.cn_sources import official_tables as tables
from app.fetching import FetchError


def office_bytes(entries, compression=ZIP_DEFLATED):
    buf = BytesIO()
    with ZipFile(buf, "w", compression=compression) as package:
        for name, body in entries:
            package.writestr(name, body)
    return buf.getvalue()


@pytest.mark.parametrize("compression", [ZIP_STORED, ZIP_DEFLATED])
def test_office_streams_all_members_at_exact_budget(monkeypatch, compression):
    entries = [("xl/workbook.xml", b"<sheet/>"), ("media/picture.bin", b"x" * 32), ("empty/", b"")]
    data = office_bytes(entries, compression)
    monkeypatch.setattr(tables, "MAX_PACKAGE_BYTES", 40)
    monkeypatch.setattr(tables, "OFFICE_CHUNK_BYTES", 7)
    read = ZipExtFile.read
    observed = []

    def bounded(stream, n=-1):
        assert 0 < n <= 7
        chunk = read(stream, n)
        observed.append(len(chunk))
        return chunk

    monkeypatch.setattr(ZipExtFile, "read", bounded)
    tables.validate_office_package(data)
    assert sum(observed) == 40
    monkeypatch.setattr(tables, "MAX_PACKAGE_BYTES", 39)
    with pytest.raises(FetchError, match="展开体积"):
        tables.validate_office_package(data)


@pytest.mark.parametrize("name", ["xl/worksheets/sheet1.xml", "word/document.xml", "media/picture.bin"])
@pytest.mark.parametrize("limit", [160, 512])
def test_office_rejects_inaccurate_member_size(monkeypatch, name, limit):
    # Simulate an inaccurate directory entry without creating a malformed file.
    data = office_bytes([("header", b"x" * 32), (name, b"y" * 129)])
    original = ZipFile.infolist

    def misreported(package):
        items = original(package)
        items[-1].file_size = 128
        return items

    monkeypatch.setattr(ZipFile, "infolist", misreported)
    monkeypatch.setattr(tables, "MAX_PACKAGE_BYTES", limit)
    with pytest.raises(FetchError, match="展开体积"):
        tables.validate_office_package(data)


@pytest.mark.parametrize("part,marker", [("word/doc.XML", "<!DoCtYpe"), ("_rels/.rels", "<!ENTITY")])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-be", "utf-16-le"])
def test_office_checks_split_xml_declarations(monkeypatch, part, marker, encoding):
    monkeypatch.setattr(tables, "OFFICE_CHUNK_BYTES", 5)
    data = office_bytes([(part, ("   " + marker).encode(encoding))])
    with pytest.raises(FetchError, match="XML"):
        tables.validate_office_package(data)


def test_office_does_not_join_tokens_across_members():
    tables.validate_office_package(office_bytes([("a.xml", b"<!DOC"), ("b.xml", b"TYPE")]))


def test_office_rejects_unreadable_package():
    with pytest.raises(FetchError, match="压缩包"):
        tables.validate_office_package(b"")
