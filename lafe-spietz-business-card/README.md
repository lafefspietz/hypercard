# [hypercard](https://github.com/lafefspietz/hypercard/)
# [doi:10.5281/zenodo.25771121](https://doi.org/10.5281/zenodo.25771121)

![hypercard.png](hypercard.png)

![hypercard.svg](hypercard.svg)


Software-generated printed circuit boards the size and shape of a business card which are self-replicating hypertext

- [hypercard.zip (Gerber Files)](hypercard.zip)
- [hypercard.json](hypercard.json)
- [hypercard.yaml](hypercard.yaml)
- [hypercard.py](hypercard.py)
- [hypercard.kicad_pcb](hypercard.kicad_pcb)
- [hypercard.kicad_pro](hypercard.kicad_pro)
- [hypercard.kicad_prl](hypercard.kicad_prl)

## Run

From Miniforge prompt:

```
python hypercard.py
```

## Setup

* **KiCad 9.0+** (`pcbnew`, `kicad-cli`)
* **Python packages:** `segno`, `pyyaml`, `svgpathtools`

```bash
"C:\Program Files\KiCad\9.0\bin\python.exe" -m pip install segno pyyaml svgpathtools
python hypercard.py
