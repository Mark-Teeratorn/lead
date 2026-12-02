#!/usr/bin/env python3
"""Check the built paper and supplement (PDF and Word) for problems the LaTeX run does not stop on.

Per PDF: LaTeX errors, undefined references or citations, floats too large for the page, overfull boxes (reported, the
IEEE Access template has its own), literal markdown left in the text (*italic*, **bold**, backticks, [[...]]), and the
page on which the IEEE Access introduction ends. Per Word file: literal markdown. Exit status 1 if anything other than
the four biography placeholders of the IEEE Access version is found.

Usage: python3 scripts/paper/check_built_outputs.py
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PDFS = {"single-column paper": ROOT / "docs/latex/manuscript", "supplement": ROOT / "docs/latex/supplement",
        "IEEE Access paper": ROOT / "docs/latex_ieeeaccess/manuscript_ieeeaccess"}
DOCX = sorted((ROOT / "docs").glob("The Inertia Problem*.docx"))
MARKDOWN = re.compile(r"(?<![\w*])\*[A-Za-z][^*\n]{0,60}\*(?![\w*])|\*\*|`|\[\[(?!PENDING: biography)|\]\](?<!author\]\])")
BIOGRAPHY = re.compile(r"\[\[PENDING: biography")


def pdf_text(path, first=None, last=None):
    cmd = ["pdftotext", "-layout"] + (["-f", str(first), "-l", str(last)] if first else []) + [str(path), "-"]
    return subprocess.run(cmd, capture_output=True, text=True).stdout


def main():
    bad = 0
    for name, stem in PDFS.items():
        log = stem.with_suffix(".log").read_text(errors="replace")
        text = pdf_text(stem.with_suffix(".pdf"))
        pages = re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(stem.with_suffix(".pdf"))], capture_output=True, text=True).stdout).group(1)
        errors = len(re.findall(r"^!", log, re.M))
        undefined = len(re.findall(r"(Reference|Citation) .* undefined", log))
        too_large = len(re.findall(r"Float too large", log))
        overfull = len(re.findall(r"Overfull", log))
        md = [m.group() for m in MARKDOWN.finditer(text)]
        bios = len(BIOGRAPHY.findall(text))
        problems = errors + undefined + too_large + len(md)
        bad += problems
        print(f"{name}: {pages} pages | errors {errors} | undefined refs {undefined} | float too large {too_large} | "
              f"overfull {overfull} | literal markdown {len(md)} {sorted(set(md))[:5] if md else ''} | biography placeholders {bios}")
        # printed table/figure numbers must match the source: caption n of the PDF starts like caption n of the source
        src = (ROOT / ("docs/manuscript_supplement.txt" if "supplement" in name else "docs/manuscript_revision_draft.txt")).read_text()
        for kind, src_re, pdf_re in (("Table", r"^Table (S?\d+): (.{25})", r"^\s*(?:TABLE|Table) (S?\d+)[.:]\s+(.{25})"),
                                     ("Figure", r"^\[\[FIGURE (S?\d+): (.{25})", r"^\s*(?:FIGURE|Figure) (S?\d+)[.:]\s+(.{25})")):
            want = {n: re.sub(r"[`*$\s]", "", c)[:15] for n, c in re.findall(src_re, src, re.M)}
            got = {n: re.sub(r"[`*$\s]", "", c)[:15] for n, c in re.findall(pdf_re, text, re.M)}
            wrong = sorted(n for n in want if n in got and got[n] != want[n])
            missing = sorted(set(want) - set(got))
            if wrong or missing:
                bad += len(wrong) + len(missing)
                print(f"   {kind} numbering: wrong {wrong} missing {missing}")
        if "IEEE" in name:
            intro_end = next((p for p in range(1, 6) if "RELATED WORK" in pdf_text(stem.with_suffix(".pdf"), p, p)), None)
            print(f"   Related Work starts on page {intro_end}, so the introduction ends on that page (required: page 2)")
            bad += intro_end != 2
    try:
        from docx import Document
        for f in DOCX:
            d = Document(str(f))
            text = "\n".join(p.text for p in d.paragraphs) + "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
            md = [m.group() for m in MARKDOWN.finditer(text)]
            bad += len(md)
            print(f"Word {f.name[-45:]}: literal markdown {len(md)} {sorted(set(md))[:5] if md else ''}")
    except ImportError:
        print("python-docx not installed: Word files not checked (run with the system python3)")
    print("PASS" if not bad else f"FAIL ({bad} problems)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
