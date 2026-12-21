import io
import struct
import zipfile
from pathlib import Path

import pytest

from app.errors import ApiError
from app.services import file_validation
from app.services.file_validation import clean_filename, kind_of
from support import CONTENT_TYPES, encrypted_pdf, image, pdf, xlsx, zip_of


def check(tmp_path: Path, name: str, content: bytes, max_pages: int = 5) -> int | None:
    path = tmp_path / "upload"
    path.write_bytes(content)
    return kind_of(name).check(path, max_pages)


@pytest.mark.parametrize(
    ("name", "content", "pages"),
    [
        ("a.pdf", pdf(3), 3),
        ("a.PDF", b"\xef\xbb\xbf" + pdf(), 1),
        ("a.png", image("PNG"), 1),
        ("a.jpg", image("JPEG"), 1),
        ("a.jpeg", image("JPEG", (3, 3)), 1),
        ("a.xlsx", xlsx(), None),
        ("a.csv", b"date,amount\n2026-01-01,10.00\n", None),
        ("a.csv", "naïve,café\n".encode(), None),
        ("a.csv", "naïve,café\n".encode("cp1252"), None),
        ("a.csv", "naïve,café\n".encode("utf-16"), None),
    ],
)
def test_accepted(tmp_path: Path, name: str, content: bytes, pages: int | None) -> None:
    assert check(tmp_path, name, content) == pages


OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512
MACRO_TYPES = CONTENT_TYPES.replace(
    "openxmlformats-officedocument.spreadsheetml.sheet.main", "ms-excel.sheet.macroEnabled.main"
)
WORD_TYPES = CONTENT_TYPES.replace("spreadsheetml", "wordprocessingml")


def corrupt_member() -> bytes:
    content = bytearray(xlsx(("xl/data.xml", b"0123456789" * 50)))
    position = content.index(b"xl/data.xml") + len("xl/data.xml") + 3
    content[position] ^= 0xFF
    return bytes(content)


@pytest.mark.parametrize(
    ("name", "content", "code", "words"),
    [
        ("a.pdf", image("PNG"), "UNSUPPORTED_FILE_TYPE", "not a PDF"),
        ("a.pdf", b"%PDF-1.7 and then nonsense", "CORRUPT_FILE", "damaged"),
        ("a.pdf", encrypted_pdf(), "CORRUPT_FILE", "password"),
        ("a.pdf", pdf(6), "TOO_MANY_PAGES", "6 pages"),
        ("a.png", image("JPEG"), "UNSUPPORTED_FILE_TYPE", "not a PNG"),
        ("a.jpg", image("PNG"), "UNSUPPORTED_FILE_TYPE", "not a JPG"),
        ("a.png", image("PNG", (300, 300))[:-60], "CORRUPT_FILE", "damaged"),
        ("a.jpg", image("JPEG", (300, 300))[:400], "CORRUPT_FILE", "damaged"),
        ("a.xlsx", b"plain text", "UNSUPPORTED_FILE_TYPE", "not an XLSX"),
        ("a.xlsx", zip_of([("readme.txt", "hi")]), "UNSUPPORTED_FILE_TYPE", "not an XLSX"),
        ("a.xlsx", xlsx(content_types=WORD_TYPES), "UNSUPPORTED_FILE_TYPE", "not an XLSX"),
        (
            "a.xlsx",
            zip_of([("[Content_Types].xml", CONTENT_TYPES)]),
            "UNSUPPORTED_FILE_TYPE",
            "not an XLSX",
        ),
        ("a.xlsx", xlsx(content_types=MACRO_TYPES), "UNSUPPORTED_FILE_TYPE", "macros"),
        ("a.xlsx", xlsx(("xl/vbaProject.bin", b"x")), "UNSUPPORTED_FILE_TYPE", "macros"),
        ("a.xlsx", xlsx()[:60], "CORRUPT_FILE", "damaged"),
        ("a.xlsx", corrupt_member(), "CORRUPT_FILE", "damaged"),
        ("a.xlsx", OLE, "UNSUPPORTED_FILE_TYPE", "not an XLSX"),
        (
            "a.xlsx",
            OLE + "EncryptedPackage".encode("utf-16-le"),
            "CORRUPT_FILE",
            "password",
        ),
        ("a.csv", pdf(), "UNSUPPORTED_FILE_TYPE", "not CSV"),
        ("a.csv", xlsx(), "UNSUPPORTED_FILE_TYPE", "not CSV"),
        ("a.csv", b"MZ\x90\x00\x03", "UNSUPPORTED_FILE_TYPE", "not CSV"),
        ("a.csv", b"\xff\xfea\x00\x00\xd8", "UNSUPPORTED_FILE_TYPE", "not CSV"),
        ("a.csv", b"a,\x81\x8d\n", "UNSUPPORTED_FILE_TYPE", "not CSV"),
        ("a.csv", b" \r\n\t\n", "CORRUPT_FILE", "empty"),
    ],
)
def test_rejected(tmp_path: Path, name: str, content: bytes, code: str, words: str) -> None:
    with pytest.raises(ApiError) as raised:
        check(tmp_path, name, content)
    assert raised.value.code == code
    assert words in raised.value.message


@pytest.mark.parametrize(
    "name", ["a.docx", "a.xlsm", "a.xls", "a.svg", "a.html", "pdf", ".pdf", ""]
)
def test_unsupported_extensions(name: str) -> None:
    with pytest.raises(ApiError) as raised:
        kind_of(name)
    assert raised.value.code == "UNSUPPORTED_FILE_TYPE"


def test_image_with_too_many_pixels(tmp_path: Path) -> None:
    bomb = bytearray(image("PNG"))
    bomb[16:24] = struct.pack(">II", 60_000, 60_000)
    with pytest.raises(ApiError) as raised:
        # The header checksum is now wrong, but the size is what must be refused first.
        import zlib

        bomb[29:33] = struct.pack(">I", zlib.crc32(bomb[12:29]))
        check(tmp_path, "a.png", bytes(bomb))
    assert raised.value.code == "FILE_TOO_LARGE"


def test_image_just_over_our_own_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_validation, "MAX_IMAGE_PIXELS", 99)
    with pytest.raises(ApiError) as raised:
        check(tmp_path, "a.png", image("PNG", (10, 10)))
    assert raised.value.code == "FILE_TOO_LARGE"


def test_zip_bomb_is_refused_without_unpacking(tmp_path: Path) -> None:
    zeros = b"\0" * (30 * 1024 * 1024)
    bomb = xlsx(*[(f"xl/{number}.xml", zeros) for number in range(7)])
    assert len(bomb) < 1024 * 1024
    with pytest.raises(ApiError) as raised:
        check(tmp_path, "a.xlsx", bomb)
    assert raised.value.code == "FILE_TOO_LARGE"


def test_zip_with_a_huge_directory_is_refused_before_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = xlsx(*[(f"xl/{'x' * 200}{number}", b"") for number in range(9_000)])

    def fail(*_: object) -> None:
        raise AssertionError("must not be opened")

    monkeypatch.setattr(zipfile, "ZipFile", fail)
    with pytest.raises(ApiError) as raised:
        check(tmp_path, "a.xlsx", content)
    assert raised.value.code == "FILE_TOO_LARGE"


def test_zip_with_too_many_entries(tmp_path: Path) -> None:
    content = xlsx(*[(f"{number}", b"") for number in range(10_000)])
    with pytest.raises(ApiError) as raised:
        check(tmp_path, "a.xlsx", content)
    assert raised.value.code == "FILE_TOO_LARGE"


def test_encrypted_zip_entries(tmp_path: Path) -> None:
    content = bytearray(xlsx())
    directory = content.index(b"PK\x01\x02")
    content[directory + 8] |= 1
    with pytest.raises(ApiError) as raised:
        check(tmp_path, "a.xlsx", bytes(content))
    assert raised.value.code == "CORRUPT_FILE"


def test_csv_split_inside_a_character(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(file_validation, "_READ_SIZE", 3)
    assert check(tmp_path, "a.csv", "aé漢字,b\n".encode()) is None


@pytest.mark.parametrize(
    ("raw", "cleaned"),
    [
        ("invoice.pdf", "invoice.pdf"),
        ("../../etc/passwd.pdf", "passwd.pdf"),
        (r"C:\Users\me\inv.pdf", "inv.pdf"),
        ("a\r\nX-Evil: 1\x00.pdf", "aX-Evil: 1.pdf"),
        ("facture-é-発票.pdf", "facture-é-発票.pdf"),
        ("evil\u202efdp.csv", "evilfdp.csv"),
        ("folder/", "unnamed"),
        ("  ", "unnamed"),
    ],
)
def test_clean_filename(raw: str, cleaned: str) -> None:
    assert clean_filename(raw) == cleaned


def test_long_filename_keeps_its_extension() -> None:
    cleaned = clean_filename("x" * 500 + ".pdf")
    assert len(cleaned) == 200
    assert cleaned.endswith(".pdf")


def test_jpeg_with_a_second_picture_is_accepted(tmp_path: Path) -> None:
    from PIL import Image

    output = io.BytesIO()
    first, second = Image.new("RGB", (20, 20)), Image.new("RGB", (10, 10))
    first.save(output, "MPO", save_all=True, append_images=[second])
    assert check(tmp_path, "photo.jpg", output.getvalue()) == 1
