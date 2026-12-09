# Seminar: feature recognition of sheet metal parts from STEP files

Everything here works offline.

| File | What it is |
|---|---|
| `Sheet_Metal_Feature_Recognition_Seminar.html` | The 46-slide deck in one file, with fonts and images inside. Open it in any browser. |
| `Sheet_Metal_Feature_Recognition_Seminar.pdf` | The same slides as a PDF, one page per slide. |
| `Speaker_Notes.md` | The speaker notes of every slide. |
| `source/` | Slide sources (HTML + CSS), as used for the online version. |
| `images/`, `fonts/` | Screenshots used in the slides; fonts (SIL Open Font License). |

**Presenting from the HTML file:** → / Space next, ← previous, **N** speaker notes, **F** full screen, **?** all keys.
`…Seminar.html#12` opens slide 12.

**Rebuilding after editing a slide in `source/slides/`:**

```
python seminar/build_offline.py     # HTML + speaker notes
node seminar/make_pdf.cjs           # PDF (needs Playwright)
```

The lab files are in `../lab/`, the web app runs with `python run_webapp.py` from the project folder.
