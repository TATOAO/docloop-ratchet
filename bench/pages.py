"""Page images for the browser, with sizes in points so diff boxes can be drawn over them."""

import json
from pathlib import Path

import pypdfium2 as pdfium


def rasterise(pdf, out_dir, dpi=144):
    out_dir = Path(out_dir)
    index = out_dir / "pages.json"
    if index.is_file():
        return json.loads(index.read_text())
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    doc = pdfium.PdfDocument(str(pdf))
    try:
        for i in range(len(doc)):
            page = doc[i]
            width, height = page.get_size()
            name = f"page-{i}.png"
            page.render(scale=dpi / 72).to_pil().save(out_dir / name, optimize=True)
            pages.append({"index": i, "png": name, "width_pt": round(width, 3), "height_pt": round(height, 3)})
            page.close()
    finally:
        doc.close()
    index.write_text(json.dumps(pages, indent=2) + "\n")
    return pages


def pair(left, right):
    return [{"index": i, "left": left[i] if i < len(left) else None, "right": right[i] if i < len(right) else None}
            for i in range(max(len(left), len(right)))]
