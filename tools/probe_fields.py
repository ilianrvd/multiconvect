"""Read-only probe: which surface fields (precip type/amount, snow, gusts, fog, ww...) do ICON-EU, GFS and IFS offer
and how far ahead. Prints only. Usage: python tools/probe_fields.py YYYY-MM-DD HH"""
import json
import re
import sys

import requests

ICON = "https://opendata.dwd.de/weather/nwp/icon-eu/grib/{hh}/"
GFS = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.{ymd}/{hh}/atmos/gfs.t{hh}z.pgrb2.0p25.f{f:03d}.idx"
IFS = "https://data.ecmwf.int/forecasts/{ymd}/{hh}z/ifs/0p25/oper/{ymd}{hh}0000-{f}h-oper-fc.index"
KEY = re.compile(r"prec|snow|rain|gust|vmax|fg|ww|vis|clc|tot_|freez|ice|sd$|sf$|ptype|cape|lpi|mn2t|mx2t|2t|2d|tcc|lcc", re.I)


def get(url, **kw):
    r = requests.get(url, timeout=60, **kw)
    r.raise_for_status()
    return r.text


def main(date, hh):
    ymd = date.replace("-", "")
    print("== ICON-EU (DWD) single-level dirs matching ==")
    names = re.findall(r'href="([a-z0-9_]+)/"', get(ICON.format(hh=hh)))
    print(len(names), "dirs;", [n for n in names if KEY.search(n)])
    for fld in ("t_2m", "tot_prec", "snow_gsp", "snow_con", "h_snow", "w_snow", "vmax_10m", "ww", "rain_gsp", "rain_con"):
        try:
            files = re.findall(rf"({fld.upper()})\.grib2", get(ICON.format(hh=hh) + fld + "/"))
            steps = sorted({int(m) for m in re.findall(rf"_{ymd}{hh}_(\d{{3}})_{fld.upper()}\.grib2", get(ICON.format(hh=hh) + fld + "/"))})
            print(f"  {fld}: {len(steps)} steps, first {steps[:3]}, last {steps[-3:]}, hourly to {max([s for i, s in enumerate(steps[1:], 1) if s - steps[i-1] == 1] or [0])}")
        except Exception as e:
            print(f"  {fld}: {type(e).__name__} {str(e)[:80]}")
    print("== GFS pgrb2.0p25 f024 inventory (matching) ==")
    try:
        txt = get(GFS.format(ymd=ymd, hh=hh, f=24))
        seen = []
        for line in txt.splitlines():
            p = line.split(":")
            if len(p) > 5 and re.search(r"SNOD|WEASD|CSNOW|CRAIN|CFRZR|CICEP|GUST|PRATE|APCP|ASNOW|VIS|TCDC|LCDC|TMP:2 m|DPT:2 m|SNOWC|WEASD|CPOFP|SFCR|CAPE", p[3]) and p[4] in ("surface", "2 m above ground", "low cloud layer", "entire atmosphere"):
                seen.append(f"{p[3]}:{p[4]}:{p[5]}")
        print(" ", sorted(set(seen)))
    except Exception as e:
        print("  GFS idx:", type(e).__name__, str(e)[:100])
    print("== IFS open data oper f24 index (params) ==")
    try:
        txt = get(IFS.format(ymd=ymd, hh=hh, f=24))
        rows = [json.loads(l) for l in txt.splitlines() if l.strip()]
        ps = sorted({(r.get("param"), r.get("levtype")) for r in rows})
        print(" ", ps)
    except Exception as e:
        print("  IFS index:", type(e).__name__, str(e)[:100])


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
