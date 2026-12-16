# -*- coding: utf-8 -*-
"""生成一个多页示例 PDF，方便本地测试 PDF.js。"""

import os


PAGE_WIDTH = 595
PAGE_HEIGHT = 842


def content_stream(title, lines):
    parts = [
        "BT",
        "/F1 22 Tf",
        "1 0 0 1 64 770 Tm",
        "(%s) Tj" % title,
        "/F1 13 Tf",
        "0 -34 Td",
        "18 TL",
    ]
    for line in lines:
        parts.append("(%s) Tj" % line)
        parts.append("T*")
    parts.append("ET")
    return "\n".join(parts).encode("latin-1")


def build_pdf(path):
    pages = [
        (
            "Sample PDF - Page 1",
            [
                "This PDF is rendered by PDF.js in the browser.",
                "Scroll down to read the next pages.",
                "",
                "The left and right arrow keys also move between pages.",
                "Reading progress is stored on the server.",
            ],
        ),
        (
            "Sample PDF - Page 2",
            [
                "A continuous scrolling PDF viewer.",
                "",
                "Pages are rendered lazily: only the pages near the",
                "viewport are painted to canvas, which keeps memory",
                "usage low even for large books.",
            ],
        ),
        (
            "Sample PDF - Page 3",
            [
                "Responsive layout: the page width follows the screen.",
                "",
                "On a phone the page fills the width; on a large",
                "monitor it is capped so lines do not get too long.",
                "",
                "The end.",
            ],
        ),
    ]

    objects = []

    def add(data):
        objects.append(data)
        return len(objects)

    catalog = add(b"<< /Type /Catalog /Pages 2 0 R >>")
    pages_obj = add(b"")  # 占位，稍后回填
    font = add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>"
    )

    page_ids = []
    for index, (title, lines) in enumerate(pages):
        stream = content_stream(title, lines)
        content_id = add(
            b"<< /Length %d >>\nstream\n" % len(stream)
            + stream
            + b"\nendstream"
        )
        page_id = add(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                "/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                % (PAGE_WIDTH, PAGE_HEIGHT, font, content_id)
            ).encode("ascii")
        )
        page_ids.append(page_id)

    objects[pages_obj - 1] = (
        "<< /Type /Pages /Kids [%s] /Count %d >>"
        % (" ".join("%d 0 R" % item for item in page_ids), len(page_ids))
    ).encode("ascii")
    objects[catalog - 1] = b"<< /Type /Catalog /Pages 2 0 R >>"

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(("%d 0 obj\n" % number).encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")

    xref_offset = len(output)
    output.extend(("xref\n0 %d\n" % (len(objects) + 1)).encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(("%010d 00000 n \n" % offset).encode("ascii"))
    output.extend(
        (
            "trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, catalog, xref_offset)
        ).encode("ascii")
    )

    with open(path, "wb") as handle:
        handle.write(output)


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    samples = os.path.join(root, "samples")
    os.makedirs(samples, exist_ok=True)
    target = os.path.join(samples, "示例 PDF.pdf")
    build_pdf(target)
    print("wrote %s (%d bytes)" % (target, os.path.getsize(target)))


if __name__ == "__main__":
    main()
