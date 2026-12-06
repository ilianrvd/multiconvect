# MultiConvect

Multi-model convective forecast for Bulgaria combining ICON-EU, GFS, and ECMWF-IFS.

## Method

ICON-EU LPI is the leading model. GFS (REFC) and IFS (MUCAPE) confirm.

- **HIGH** — ICON + GFS + IFS agree
- **MED** — ICON + one other model
- **LOW** — ICON only, or GFS+IFS without ICON

## Install

```
conda create -n multiconvect python=3.11 -y
conda activate multiconvect
conda install -c conda-forge "xarray>=2025.1,<2026.10" "pandas>=2.2,<4" "cfgrib>=0.9.14,<0.10" "eccodes>=2.37,<3" "scipy>=1.13,<2" "numpy>=2,<3" matplotlib=3.9 "cartopy>=0.24,<0.27" "shapely>=2,<3" "pyyaml>=6,<7" "requests>=2.31,<3" -y
pip install "herbie-data>=2026.1,<2026.12"
```

Versions have upper bounds (`requirements.txt` is the canonical list; the workflows use the same bounds). `.github/workflows/deps-probe.yml` installs the newest versions without the bounds every Monday, runs the tests and opens an issue when a version is outside the bounds or a test fails only with the newest versions. Raise a bound only in a PR.

## Usage

```
python run.py --run 0
python run.py --run 0 --fxx 12
python run.py --date 2026-07-24 --run 0 --fxx 12
```

Output maps are saved in `output/maps/`.