"""Fetch public vocabulary references only. Run separately before a fresh build."""

from base import EXT, save
import subprocess
import urllib.request
import hashlib

urls = {
    "google-en.txt": "https://www.google.com/basepages/producttype/taxonomy-with-ids.en-US.txt",
    "food.json": "https://world.openfoodfacts.org/data/taxonomies/categories.json",
    "faa-chart.pdf": "https://www.faa.gov/hazmat/packsafe/printable-chart",
}


def main():
    for name, url in urls.items():
        dst = EXT / name
        if dst.is_file():
            continue
        with urllib.request.urlopen(url, timeout=75) as response:
            contents = response.read(32 * 1024 * 1024)
        if not contents.startswith(
            {"txt": b"# Google_Product", "json": b"{", "pdf": b"%PDF"}[
                name.split(".")[-1]
            ]
        ):
            raise ValueError("Unexpected reference " + name)
        dst.write_bytes(contents)
    if not (EXT / "faa.txt").exists():
        subprocess.run(
            ["pdftotext", "-layout", str(EXT / "faa-chart.pdf"), str(EXT / "faa.txt")],
            check=True,
        )
    meta = {
        name: dict(
            url=url, sha256=hashlib.sha256((EXT / name).read_bytes()).hexdigest()
        )
        for name, url in urls.items()
    }
    save(EXT / "sources.json", meta)


if __name__ == "__main__":
    main()
