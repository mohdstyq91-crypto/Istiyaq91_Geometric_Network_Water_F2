# -*- coding: utf-8 -*-
"""
export_errors_to_shapefile.py
Turns the findings CSV written by DMA_ASNAB2_GN_Manager tools 6 / 7 / 9
(Disconnected_*.csv, Verify_*.csv, QC_*_findings.csv) into POINT shapefiles
you can load in ArcMap and inspect. READ-ONLY with respect to your geodatabase:
it only reads the CSV and writes new shapefiles (never overwrites: an existing
name gets a time stamp).

Python 2.7 / ArcGIS Desktop 10.8 (ArcPy). Run either way:
  1) Command prompt:
       C:\\Python27\\ArcGIS10.8\\python.exe export_errors_to_shapefile.py [findings.csv] [output_folder]
  2) Edit the DEFAULT paths below and run it from ArcMap's Python window / IDLE.

Output (in OUT_FOLDER):
  Errors_<csvname>.shp               all findings
  Err_<CHECK>.shp ...                one shapefile per finding type (SPLIT_BY_CHECK = True)
Fields (shapefile names are limited to 10 characters):
  CHK_TYPE, SEVERITY, FEAT_CLASS, SRC_OID (OBJECTID in the source class),
  DETAIL, PROP_ACT, NEW_X, NEW_Y (proposed position; 0 when there is none), APPROVED
"""
import os
import re
import sys
import csv
import io
import time

import arcpy

# ----------------------------------------------------------------------------
# EDIT THESE DEFAULTS (command-line arguments override them)
# ----------------------------------------------------------------------------
CSV_PATH = r"C:\OXY GIS\RAMESH GIS\15-12-2026\Bowsher_Final-GIS-Data-V1-23.11.2025\output\Disconnected_NAMA_Water_20261215_164437.csv"
OUT_FOLDER = r"C:\OXY GIS\RAMESH GIS\15-12-2026\Bowsher_Final-GIS-Data-V1-23.11.2025\output\error_shapefiles"
EPSG = 32640                      # WGS 1984 UTM Zone 40N
SPLIT_BY_CHECK = True             # also write one shapefile per finding type
INCLUDE_SEVERITIES = None         # None = all, or e.g. ["ERROR", "WARN"]
# ----------------------------------------------------------------------------

FIELDS = [
    ("CHK_TYPE", "TEXT", 40),
    ("SEVERITY", "TEXT", 10),
    ("FEAT_CLASS", "TEXT", 40),
    ("SRC_OID", "LONG", None),
    ("DETAIL", "TEXT", 254),
    ("PROP_ACT", "TEXT", 20),
    ("NEW_X", "DOUBLE", None),
    ("NEW_Y", "DOUBLE", None),
    ("APPROVED", "TEXT", 5),
]
FIELD_NAMES = [f[0] for f in FIELDS]


def text(v):
    """Unicode text on both Python 2 and 3."""
    if v is None:
        return u""
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return v if not isinstance(v, type(u"")) else v


def to_float(v):
    try:
        v = text(v).strip()
        return float(v) if v else None
    except ValueError:
        return None


def read_findings(path):
    if sys.version_info[0] < 3:
        f = open(path, "rb")
    else:
        f = io.open(path, "r", newline="", encoding="utf-8-sig")
    try:
        raw = list(csv.DictReader(f))
    finally:
        f.close()
    rows = []
    for r in raw:
        clean = {}
        for k, v in r.items():
            key = text(k).replace(u"\ufeff", u"").strip().upper()
            clean[key] = text(v).replace(u"\ufeff", u"").strip()
        rows.append(clean)
    return rows


def pick(r, *names):
    for n in names:
        if n in r:
            return r[n]
    return u""


def unique_name(folder, base):
    base = re.sub(r"[^A-Za-z0-9_]", "_", base)
    if not base[0].isalpha():
        base = "E_" + base
    base = base[:60]
    name = base
    if os.path.exists(os.path.join(folder, name + ".shp")):
        name = "%s_%s" % (base[:44], time.strftime("%H%M%S"))
    return name


def write_shapefile(folder, base, rows, sr):
    """rows: list of dicts with X, Y. Returns the .shp path."""
    name = unique_name(folder, base)
    shp = os.path.join(folder, name + ".shp")
    arcpy.CreateFeatureclass_management(folder, name + ".shp", "POINT", spatial_reference=sr)
    for fname, ftype, flen in FIELDS:
        if flen:
            arcpy.AddField_management(shp, fname, ftype, field_length=flen)
        else:
            arcpy.AddField_management(shp, fname, ftype)
    cur = arcpy.da.InsertCursor(shp, ["SHAPE@XY"] + FIELD_NAMES)
    n = 0
    try:
        for r in rows:
            x, y = to_float(pick(r, "X")), to_float(pick(r, "Y"))
            if x is None or y is None:
                continue
            nx = to_float(pick(r, "NEW_X"))
            ny = to_float(pick(r, "NEW_Y"))
            try:
                oid = int(float(pick(r, "OBJECTID", "OID") or 0))
            except ValueError:
                oid = 0
            cur.insertRow([(x, y),
                           pick(r, "CHECK", "CATEGORY")[:40],
                           pick(r, "SEVERITY")[:10],
                           pick(r, "FEATURE_CLASS", "FEATURECLASS")[:40],
                           oid,
                           pick(r, "DETAIL")[:254],
                           pick(r, "PROPOSED_ACTION", "ACTION")[:20],
                           nx if nx is not None else 0.0,
                           ny if ny is not None else 0.0,
                           pick(r, "APPROVED", "APPROVE")[:5]])
            n += 1
    finally:
        del cur
    return shp, n


def main(csv_path=None, out_folder=None):
    csv_path = csv_path or CSV_PATH
    out_folder = out_folder or OUT_FOLDER
    if not os.path.isfile(csv_path):
        raise IOError("Findings CSV not found: %s" % csv_path)
    if not os.path.isdir(out_folder):
        os.makedirs(out_folder)

    rows = read_findings(csv_path)
    if INCLUDE_SEVERITIES:
        keep = [s.upper() for s in INCLUDE_SEVERITIES]
        rows = [r for r in rows if pick(r, "SEVERITY").upper() in keep]
    located = [r for r in rows if to_float(pick(r, "X")) is not None and to_float(pick(r, "Y")) is not None]
    print("Read %d findings; %d have coordinates (%d skipped, e.g. empty geometry)."
          % (len(rows), len(located), len(rows) - len(located)))
    if not located:
        print("Nothing to export.")
        return []

    sr = arcpy.SpatialReference(EPSG)
    stem = os.path.splitext(os.path.basename(csv_path))[0]
    made = []
    shp, n = write_shapefile(out_folder, "Errors_" + stem, located, sr)
    print("  %-45s %4d points" % (os.path.basename(shp), n))
    made.append(shp)

    if SPLIT_BY_CHECK:
        groups = {}
        for r in located:
            groups.setdefault(pick(r, "CHECK", "CATEGORY") or "UNKNOWN", []).append(r)
        for chk in sorted(groups):
            shp, n = write_shapefile(out_folder, "Err_" + chk, groups[chk], sr)
            print("  %-45s %4d points" % (os.path.basename(shp), n))
            made.append(shp)
    print("Done. Add the .shp files to ArcMap (File > Add Data) and label by CHK_TYPE / SRC_OID.")
    return made


if __name__ == "__main__":
    a = sys.argv[1:]
    main(a[0] if len(a) > 0 else None, a[1] if len(a) > 1 else None)