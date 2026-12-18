# Vendored KaTeX (local, offline math typesetting)

- **Package:** `katex` **0.19.1** (MIT License, see `LICENSE` in this folder)
- **Source:** `https://registry.npmjs.org/katex/-/katex-0.19.1.tgz`
- **npm integrity:** `sha512-jG8uKntjSEcm2EpQOh0XturpPuuC9r3Sq5HLHdsFdWZT27E672SF19QEi+of0/YeOy15lDgRhKvr5614uRrEfA==`
- **Tarball SHA-256:** `24DA5A599EB2FCEDE2E270B99A6FF48BCA816BEECC95FEEB84E8CCCBD1BB34FD`
- **Files copied unmodified from `package/dist/`:**
  - `katex.mjs` (ES module; SHA-256 `5F0C3749F8B28CE1A63B68DE34D3950BB4AA1A9E0130865E4B09ECC9A250C8B7`)
  - `katex.min.css` (SHA-256 `00E0B094171B07F58422075F469B4FEAC2B2F7BCE1AEEC943C08DA4D697F4DCF`)
  - `fonts/*.woff2` (20 files). The stylesheet also lists `.woff`/`.ttf` fallbacks; browsers
    that support WOFF2 (all current Chrome, Edge, Firefox, Safari) never request them, so they
    are intentionally omitted to keep the footprint small (~0.9 MB total).

Used only by `web/workbench/math.js` for presentation of assistant replies. It is loaded
lazily from the local Workbench server; no CDN, network fetch or build step is involved.
Rendering is restricted (`trust: false`, bounded size/expansion, fresh macros per
expression, errors fall back to escaped source). To upgrade, replace these files from a
newer pinned tarball and update this note.
