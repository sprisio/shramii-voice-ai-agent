# Architecture exports

| Page | Print | Full resolution | Vector |
|---|---|---|---|
| [Implemented workflow](../ENGINEERING.md) | [PDF](AGENT_FLOW.pdf) | [PNG](AGENT_FLOW.png) | [SVG](AGENT_FLOW.svg) |
| [Proposed integration](../INTEGRATION_DESIGN.md) | [PDF](INTEGRATION_DESIGN.pdf) | [PNG](INTEGRATION_DESIGN.png) | [SVG](INTEGRATION_DESIGN.svg) |

Edit [render_diagrams.py](../../scripts/render_diagrams.py) for text, routing and layout. From the repository root in Windows PowerShell with the existing Python 3.11 environment and Windows fonts, install the optional rendering tools once into the ignored cache.

```powershell
& .\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --only-binary=:all: --target .cache/diagram-tools PyMuPDF==1.26.7 fonttools==4.61.1
```

Regenerate both pages locally whenever the source changes.

```powershell
& .\.venv\Scripts\python.exe -m scripts.render_diagrams
```

The renderer embeds subset fonts in searchable A4 landscape PDFs and exports SVG outlines for portable display. Edit the Python source because the SVG outlines lose text editing. Each 300 dpi PNG is 3508 × 2481 pixels. The renderer checks label fit, PDF text and bounds, embedded fonts, page count, SVG parsing and raster size. Inspect both complete page renders in `.cache/diagram-previews` for connector direction, contrast and spacing. Compare the grouped flow against the [graph edges](../workflow.mmd) and the contracts against the [routes](../ENGINEERING.md) after any behavior changes. No external rendering service or application provider is required.
