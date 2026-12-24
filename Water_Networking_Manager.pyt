# -*- coding: utf-8 -*-
"""
Water_Networking_Manager.pyt   (version 1.6.0)

Python toolbox for ArcGIS Desktop 10.8.2 (Standard) / Python 2.7 / ArcPy.
Creates, audits, quality-controls and reports on the NEW, independent water
geometric network  DMA_ASNAB2_GN\\DMA_ASNAB2_Water_GN  inside a file geodatabase.

SAFETY RULES BUILT IN
  * Only the nine DMA_* classes inside the NEW feature dataset are ever touched.
  * Existing datasets / networks (e.g. Water\\Water_Net, Network\\Network_Net) are
    never modified. Dataset / network names equal to those are refused.
  * Nothing is ever snapped. Geometry is only moved by tool 7 in
    APPLY_APPROVED mode, for rows you have marked APPROVED=YES in a report.
  * Existing feature classes / networks are never overwritten or deleted,
    except tool 8, which can delete and re-create ONLY the new network.
"""
import io
import os
import re
import sys
import csv
import math
import time
import logging
import traceback

import arcpy

try:
    unicode
except NameError:  # Python 3 (only used for off-line syntax tests)
    unicode = str

VERSION = "1.6.0"
SR_EPSG = 32640
DEF_DATASET = "DMA_ASNAB2_GN"
DEF_NETWORK = "DMA_ASNAB2_Water_GN"
PROTECTED = ("water", "water_net", "network", "network_net")

MAINS = "DMA_Mains"
LATERALS = "DMA_Laterals"
LATERAL_POINTS = "DMA_Lateral_Points"

# (name, geometry type for CreateFeatureclass, network role, expected shapeType)
FC_SPEC = [
    ("DMA_Mains", "POLYLINE", "COMPLEX_EDGE", "Polyline"),
    ("DMA_Laterals", "POLYLINE", "SIMPLE_EDGE", "Polyline"),
    ("DMA_Fittings", "POINT", "SIMPLE_JUNCTION", "Point"),
    ("DMA_System_Valves", "POINT", "SIMPLE_JUNCTION", "Point"),
    ("DMA_Control_Valves", "POINT", "SIMPLE_JUNCTION", "Point"),
    ("DMA_Hydrants", "POINT", "SIMPLE_JUNCTION", "Point"),
    ("DMA_Flow_Meters", "POINT", "SIMPLE_JUNCTION", "Point"),
    ("DMA_Services", "POINT", "SIMPLE_JUNCTION", "Point"),
    ("DMA_Lateral_Points", "POINT", "SIMPLE_JUNCTION", "Point"),
]
ALL_NAMES = [s[0] for s in FC_SPEC]
JUNCTIONS = [s[0] for s in FC_SPEC if s[2] == "SIMPLE_JUNCTION"]
ROLE_OF = dict((s[0], s[2]) for s in FC_SPEC)

# (field, ArcGIS type keyword, length or None, Describe() type name)
COMMON_FIELDS = [
    ("ASSET_ID", "TEXT", 50, "String"),
    ("ASSET_NAME", "TEXT", 100, "String"),
    ("ASSET_TYPE", "TEXT", 50, "String"),
    ("STATUS", "TEXT", 30, "String"),
    ("INSTALL_DATE", "DATE", None, "Date"),
    ("REMARKS", "TEXT", 255, "String"),
]
EDGE_FIELDS = [
    ("MATERIAL", "TEXT", 50, "String"),
    ("DIAMETER_MM", "DOUBLE", None, "Double"),
]
LATERAL_FIELDS = [("LATERAL_CODE", "SHORT", None, "SmallInteger")]
SUBTYPE_FIELD = "LATERAL_CODE"
SUBTYPES = {1: "SERVICE_LATERAL", 2: "HYDRANT_LATERAL"}

# Edge-junction connectivity design (see section 6 of the master prompt)
RULES = [
    (MAINS, None, "ALL", list(JUNCTIONS)),
    (LATERALS, 1, "SERVICE_LATERAL", ["DMA_Fittings", "DMA_Services", "DMA_Lateral_Points"]),
    (LATERALS, 2, "HYDRANT_LATERAL", ["DMA_Fittings", "DMA_Hydrants", "DMA_Lateral_Points"]),
]
LATERAL_ALLOWED = {1: RULES[1][3], 2: RULES[2][3]}

# Layer-name -> target class used by tool 10 when the target cell is left blank.
DEFAULT_SOURCE_MAP = {
    "fittings": "DMA_Fittings",
    "flow_meters": "DMA_Flow_Meters",
    "hydrants": "DMA_Hydrants",
    "lateral_points": "DMA_Lateral_Points",
    "control_valves": "DMA_Control_Valves",
    "laterals": "DMA_Laterals",
    "mains": "DMA_Mains",
}


# ---------------------------------------------------------------------------
# NETWORK PROFILES
#   NAMA_11 : classes ALREADY exist (Mains, Laterals, Fittings ...). The toolbox
#             never creates or edits them; it builds/audits/QCs the network on them.
#   DMA_9    : the new empty DMA_* design from the master prompt (toolbox creates them).
# ---------------------------------------------------------------------------
PROF_NAMA = "NAMA_11 (existing feature classes)"
PROF_PW = "DMA_9 (new empty feature classes)"
_NAMA_JUNC = ["Fittings", "Flow_Meters", "Hydrants", "Control_Valves", "Air_Valve",
              "Meter", "Pressure_Point", "Sampling_Point", "Lateral_Points"]
_NAMA_SPEC = ([("Mains", "POLYLINE", "COMPLEX_EDGE", "Polyline"),
               ("Laterals", "POLYLINE", "SIMPLE_EDGE", "Polyline")] +
              [(n, "POINT", "SIMPLE_JUNCTION", "Point") for n in _NAMA_JUNC])
PROFILES = {
    PROF_PW: dict(MANAGED=True, FIELDS=True, FC_SPEC=list(FC_SPEC), SUBTYPES=dict(SUBTYPES),
                  RULES=list(RULES), MAINS="DMA_Mains", LATERALS="DMA_Laterals",
                  LATERAL_POINTS="DMA_Lateral_Points", network=DEF_NETWORK, dataset=DEF_DATASET),
    PROF_NAMA: dict(MANAGED=False, FIELDS=False, FC_SPEC=_NAMA_SPEC, SUBTYPES={},
                    RULES=[("Mains", None, "ALL", list(_NAMA_JUNC))], MAINS="Mains",
                    LATERALS="Laterals", LATERAL_POINTS="Lateral_Points",
                    network="NAMA_Water_Net", dataset=""),
}
MANAGED = True
FIELDS_ENFORCED = True


def set_profile(label):
    """Re-points the module-level class lists at the chosen profile."""
    global MANAGED, FIELDS_ENFORCED, FC_SPEC, ALL_NAMES, JUNCTIONS, ROLE_OF, RULES
    global LATERAL_ALLOWED, SUBTYPES, MAINS, LATERALS, LATERAL_POINTS
    p = PROFILES.get(label) or PROFILES[PROF_NAMA]
    MANAGED = p["MANAGED"]
    FIELDS_ENFORCED = p["FIELDS"]
    FC_SPEC = p["FC_SPEC"]
    SUBTYPES = p["SUBTYPES"]
    RULES = p["RULES"]
    MAINS, LATERALS, LATERAL_POINTS = p["MAINS"], p["LATERALS"], p["LATERAL_POINTS"]
    ALL_NAMES = [x[0] for x in FC_SPEC]
    JUNCTIONS = [x[0] for x in FC_SPEC if x[2] == "SIMPLE_JUNCTION"]
    ROLE_OF = dict((x[0], x[2]) for x in FC_SPEC)
    LATERAL_ALLOWED = dict((r[1], r[3]) for r in RULES if r[0] == LATERALS and r[1] is not None)


set_profile(PROF_NAMA)

FINDING_HEADER = ["CHECK", "SEVERITY", "FEATURE_CLASS", "OBJECTID", "X", "Y",
                  "DETAIL", "PROPOSED_ACTION", "NEW_X", "NEW_Y", "APPROVED", "KROOKI"]
KROOKI_CLASS = "Krooki_Boundaries"
KROOKI_NAME_FIELDS = ["KROOKI_NO", "KROOKI_NAME", "KROOKI", "BOUNDARY", "BOUNDARY_NAME", "NAME", "NAME_EN",
                      "LABEL", "CODE", "ID"]
CUR_FOLDER = [None]
DISCONNECT_CHECKS = ("DISCONNECTED_JUNCTION", "JUNCTION_ON_LATERAL_INTERIOR",
                     "DANGLING_EDGE_END", "EDGE_END_ON_EDGE_INTERIOR_NO_JUNCTION",
                     "ISOLATED_EDGE")


# ----------------------------------------------------------------------------
# Generic helpers: messaging / logging / csv
# ----------------------------------------------------------------------------
class Ctx(object):
    """Sends messages to the geoprocessing window AND to a log file."""

    def __init__(self, messages, folder, tag):
        self.m = messages
        self.logger = None
        self.handler = None
        self.log_path = None
        try:
            if not os.path.isdir(folder):
                os.makedirs(folder)
            self.log_path = os.path.join(
                folder, "Water_Networking_Manager_%s.log" % time.strftime("%Y%m%d"))
            self.logger = logging.getLogger("Water_Networking_Manager_" + tag)
            self.logger.setLevel(logging.INFO)
            self.handler = logging.FileHandler(self.log_path)
            self.handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s [" + tag + "] %(message)s"))
            self.logger.addHandler(self.handler)
        except Exception:
            self.logger = None

    def _log(self, level, text):
        if self.logger is not None:
            try:
                getattr(self.logger, level)(text)
            except Exception:
                pass

    def info(self, text):
        self.m.addMessage(text)
        self._log("info", text)

    def warn(self, text):
        self.m.addWarningMessage(text)
        self._log("warning", text)

    def err(self, text):
        self.m.addErrorMessage(text)
        self._log("error", text)

    def close(self):
        if self.logger is not None and self.handler is not None:
            self.logger.removeHandler(self.handler)
            self.handler.close()


def _s(v):
    if v is None:
        return ""
    if sys.version_info[0] < 3:
        if isinstance(v, unicode):
            return v.encode("utf-8")
        return v if isinstance(v, str) else str(v)
    return str(v)


def write_csv(path, header, rows):
    """Excel-friendly CSV (UTF-8 with BOM)."""
    if sys.version_info[0] < 3:
        f = open(path, "wb")
        f.write(b"\xef\xbb\xbf")
    else:
        f = io.open(path, "w", newline="", encoding="utf-8-sig")
    try:
        w = csv.writer(f)
        w.writerow([_s(h) for h in header])
        for r in rows:
            w.writerow([_s(v) for v in r])
    finally:
        f.close()


def read_csv_dicts(path):
    if sys.version_info[0] < 3:
        f = open(path, "rb")
    else:
        f = io.open(path, "r", newline="", encoding="utf-8-sig")
    try:
        data = list(csv.DictReader(f))
    finally:
        f.close()
    out = []
    for r in data:
        clean = {}
        for k, v in r.items():
            kk = (k or "").replace("\xef\xbb\xbf", "").replace(u"\ufeff", "").strip().upper()
            clean[kk] = (v or "").strip()
        out.append(clean)
    return out


def now_tag():
    return time.strftime("%Y%m%d_%H%M%S")


def val(params, name, default=None):
    """Parameter value: numbers/booleans as-is, everything else as plain text.
    (p.datatype returns display names such as 'Workspace', so never test it.)"""
    for p in params:
        if p.name == name:
            v = p.value
            if v is None:
                return default
            if isinstance(v, (bool, int, float)):
                return v
            t = p.valueAsText
            return t if t else default
    return default


def out_folder(params, gdb):
    f = val(params, "out_folder")
    if f:
        return f
    return os.path.dirname(gdb.rstrip("\\/")) or os.getcwd()


def new_params(spec):
    """spec: list of dicts -> arcpy.Parameter list."""
    out = []
    for s in spec:
        p = arcpy.Parameter(displayName=s["label"], name=s["name"], datatype=s["type"],
                            parameterType=s.get("ptype", "Required"), direction="Input")
        if "default" in s:
            p.value = s["default"]
        if "filter" in s:
            p.filter.type = "ValueList"
            p.filter.list = s["filter"]
        out.append(p)
    return out


P_GDB = {"label": "File geodatabase (e.g. DMA-ASNAB2.gdb)", "name": "gdb", "type": "DEWorkspace"}
P_PROFILE = {"label": "Network profile", "name": "profile", "type": "GPString",
             "default": PROF_NAMA, "filter": [PROF_NAMA, PROF_PW]}
P_DS = {"label": "Feature dataset name (blank = auto-detect the dataset holding the classes)",
        "name": "dataset", "type": "GPString", "ptype": "Optional"}
P_Z = {"label": "Z snap tolerance (leave EMPTY = XY only, recommended)", "name": "ztol", "type": "GPDouble", "ptype": "Optional"}
P_GN = {"label": "Geometric network name (blank = profile default)", "name": "network",
        "type": "GPString", "ptype": "Optional"}
P_TOL = {"label": "Coincidence tolerance (map units, metres in UTM)", "name": "tol",
         "type": "GPDouble", "default": 0.01}
P_OUT = {"label": "Output folder for reports/logs (blank = folder containing the .gdb)",
         "name": "out_folder", "type": "DEFolder", "ptype": "Optional"}

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def prep_gdb_param(params):
    for p in params:
        if p.name == "gdb":
            p.filter.list = ["Local Database"]


def validate_common(params):
    d = dict((p.name, p) for p in params)
    g = d.get("gdb")
    if g is not None and g.value is not None:
        if not g.valueAsText.lower().endswith(".gdb"):
            g.setErrorMessage("Select a file geodatabase folder ending in .gdb.")
    managed = True
    pr = d.get("profile")
    if pr is not None and pr.value:
        managed = PROFILES.get(pr.valueAsText, PROFILES[PROF_NAMA])["MANAGED"]
    for key in ("dataset", "network"):
        p = d.get(key)
        if p is not None and p.value:
            t = p.valueAsText
            if t.lower() in PROTECTED and (key == "network" or managed):
                p.setErrorMessage("'%s' is a protected existing name. Choose a different name." % t)
            elif not NAME_RE.match(t):
                p.setErrorMessage("Use letters, digits and underscores only; start with a letter.")
    for key in ("tol", "search"):
        p = d.get(key)
        if p is not None and p.value is not None and p.value <= 0:
            p.setErrorMessage("Must be greater than zero.")


def guard_names(dataset, network=None):
    if MANAGED and dataset.lower() in PROTECTED:
        raise RuntimeError("Dataset name '%s' is protected." % dataset)
    if network is not None and network.lower() in PROTECTED:
        raise RuntimeError("Network name '%s' is protected." % network)


def get_gn(params):
    n = val(params, "network")
    if n:
        return n
    p = val(params, "profile") or PROF_NAMA
    return PROFILES[p]["network"]


def get_ds(params, gdb, ctx):
    ds = val(params, "dataset")
    if ds:
        return ds
    if MANAGED:
        return DEF_DATASET
    arcpy.env.workspace = gdb
    found = []
    for d in (arcpy.ListDatasets("*", "Feature") or []):
        if all(arcpy.Exists(os.path.join(gdb, d, n)) for n in ALL_NAMES):
            found.append(d)
    if len(found) == 1:
        ctx.info("Auto-detected feature dataset: " + found[0])
        return found[0]
    raise RuntimeError("Could not auto-detect the feature dataset (candidates: %s). "
                       "Type its name in the Feature dataset parameter." % (", ".join(found) or "none"))


def get_count(path):
    return int(arcpy.GetCount_management(path).getOutput(0))


def make_backup(gdb, ctx):
    base = gdb[:-4] if gdb.lower().endswith(".gdb") else gdb
    dst = "%s_BACKUP_%s.gdb" % (base, now_tag())
    ctx.info("Creating backup copy of the whole geodatabase: " + dst)
    arcpy.Copy_management(gdb, dst)
    if not arcpy.Exists(dst):
        raise RuntimeError("Backup was not created - stopping.")
    ctx.info("Backup created OK.")
    return dst


# ----------------------------------------------------------------------------
# Building blocks: dataset / feature classes / network
# ----------------------------------------------------------------------------
def ensure_dataset(gdb, ds, ctx):
    fd = os.path.join(gdb, ds)
    if arcpy.Exists(fd):
        sr = arcpy.Describe(fd).spatialReference
        if sr.factoryCode != SR_EPSG:
            msg = ("Dataset %s uses %s (%s), not EPSG:%d." % (ds, sr.name, sr.factoryCode, SR_EPSG))
            if MANAGED:
                raise RuntimeError(msg + " Nothing was changed.")
            ctx.warn(msg + " (existing data - kept, just noting it)")
        else:
            ctx.info("Feature dataset %s exists with EPSG:%d - kept as is." % (ds, SR_EPSG))
        return fd
    if not MANAGED:
        raise RuntimeError("Feature dataset %s not found. This profile uses EXISTING classes; "
                           "this tool never creates it." % ds)
    ctx.info("Creating feature dataset %s (WGS 1984 UTM Zone 40N, EPSG:%d)" % (ds, SR_EPSG))
    arcpy.CreateFeatureDataset_management(gdb, ds, arcpy.SpatialReference(SR_EPSG))
    return fd


def expected_fields(name):
    if not FIELDS_ENFORCED:
        return []
    f = list(COMMON_FIELDS)
    if name in (MAINS, LATERALS):
        f += EDGE_FIELDS
    if name == LATERALS:
        f += LATERAL_FIELDS
    return f


def ensure_feature_classes(gdb, ds, ctx):
    fd = os.path.join(gdb, ds)
    if not MANAGED:
        ctx.info("Profile uses EXISTING classes: verifying only, nothing is created or edited.")
        missing = []
        for name, geom, role, shape in FC_SPEC:
            fc = os.path.join(fd, name)
            if not arcpy.Exists(fc):
                missing.append(name)
                continue
            d = arcpy.Describe(fc)
            if d.shapeType != shape:
                raise RuntimeError("%s is %s, expected %s." % (name, d.shapeType, shape))
            ctx.info("  %s OK (%s, %d features, featureType=%s)" % (name, shape, get_count(fc), d.featureType))
        if missing:
            raise RuntimeError("Missing classes in %s: %s" % (ds, ", ".join(missing)))
        return
    # Class names must be unique across the WHOLE geodatabase (not just the dataset).
    # A same-named class in another dataset makes CreateFeatureclass fail with ERROR 999999.
    clash = {}
    old_ws = arcpy.env.workspace
    try:
        arcpy.env.workspace = gdb
        for n in (arcpy.ListFeatureClasses() or []) + (arcpy.ListTables() or []):
            if n in ALL_NAMES:
                clash[n] = "(geodatabase root)"
        for dsn in (arcpy.ListDatasets("*", "Feature") or []):
            if dsn.lower() == ds.lower():
                continue
            for n in (arcpy.ListFeatureClasses("*", "", dsn) or []):
                if n in ALL_NAMES:
                    clash[n] = dsn
    finally:
        arcpy.env.workspace = old_ws
    if clash:
        raise RuntimeError("Class names must be unique across the geodatabase. Already used: %s. "
                           "Nothing was created. Rename the new classes (prefix) and retry." %
                           "; ".join("%s in %s" % (n, w) for n, w in sorted(clash.items())))
    for name, geom, role, shape in FC_SPEC:
        fc = os.path.join(fd, name)
        if arcpy.Exists(fc):
            d = arcpy.Describe(fc)
            if d.shapeType != shape:
                raise RuntimeError("%s exists but is %s, expected %s." % (name, d.shapeType, shape))
            ctx.info("%s already exists (%s) - kept; only missing fields will be added." % (name, shape))
        else:
            ctx.info("Creating empty feature class %s (%s)" % (name, geom))
            arcpy.CreateFeatureclass_management(fd, name, geom)
        have = dict((f.name.upper(), f) for f in arcpy.ListFields(fc))
        for fname, ftype, flen, dtype in expected_fields(name):
            if fname.upper() in have:
                if have[fname.upper()].type != dtype:
                    ctx.warn("%s.%s exists with type %s (expected %s) - not changed."
                             % (name, fname, have[fname.upper()].type, dtype))
                continue
            if flen:
                arcpy.AddField_management(fc, fname, ftype, field_length=flen)
            else:
                arcpy.AddField_management(fc, fname, ftype)
            ctx.info("  added field %s.%s" % (name, fname))
    ensure_lateral_subtypes(os.path.join(fd, LATERALS), ctx)


def ensure_lateral_subtypes(fc, ctx):
    st = arcpy.da.ListSubtypes(fc)
    cur_field = ""
    for code in st:
        cur_field = st[code].get("SubtypeField", "") or cur_field
    if not cur_field:
        arcpy.SetSubtypeField_management(fc, SUBTYPE_FIELD)
        ctx.info("Subtype field set to %s on %s" % (SUBTYPE_FIELD, LATERALS))
    elif cur_field.upper() != SUBTYPE_FIELD:
        raise RuntimeError("%s already uses subtype field %s - not changed." % (LATERALS, cur_field))
    st = arcpy.da.ListSubtypes(fc)
    for code in sorted(SUBTYPES):
        if code in st:
            if st[code].get("Name") != SUBTYPES[code]:
                ctx.warn("Subtype %d exists as '%s' (expected '%s') - not changed."
                         % (code, st[code].get("Name"), SUBTYPES[code]))
            continue
        arcpy.AddSubtype_management(fc, code, SUBTYPES[code])
        ctx.info("Added subtype %d = %s" % (code, SUBTYPES[code]))


def find_network(fd, network):
    """Returns the full path of the named geometric network in the dataset, or None."""
    for c in arcpy.Describe(fd).children:
        if (getattr(c, "dataType", "") or getattr(c, "datatype", "")) == "GeometricNetwork" and c.name.lower() == network.lower():
            return os.path.join(fd, c.name)
    # fallback: ask for the network directly (some sessions do not list it among the children)
    direct = os.path.join(fd, network)
    try:
        if arcpy.Exists(direct) and (getattr(arcpy.Describe(direct), "dataType", "") == "GeometricNetwork"):
            return direct
    except Exception:
        pass
    return None


def network_roles_string():
    return ";".join("%s %s NO" % (n, r) for n, g, r, s in FC_SPEC)


def diagnose_classes(fd, ctx):
    """Read-only report to find WHY CreateGeometricNetwork rejects a class (ERROR 000020)."""
    ctx.info("--- DIAGNOSTICS (read-only) ---")
    try:
        d = arcpy.Describe(fd)
        kids = [(c.name, getattr(c, "dataType", "")) for c in d.children]
        ctx.info("Dataset %s contains %d items: %s" % (os.path.basename(fd), len(kids),
                 ", ".join("%s[%s]" % k for k in kids)))
        have = dict((k[0].lower(), k[0]) for k in kids)
        ctx.info("Dataset spatial reference: %s (EPSG %s)" % (d.spatialReference.name, d.spatialReference.factoryCode))
    except Exception as ex:
        ctx.warn("Could not describe the dataset: %s" % ex)
        have = {}
    for n, g, r, sh in FC_SPEC:
        if n.lower() in have and have[n.lower()] != n:
            ctx.warn("%s: stored as '%s' (different capitalisation)" % (n, have[n.lower()]))
        try:
            x = arcpy.Describe(os.path.join(fd, n))
            flds = [f.name for f in arcpy.ListFields(os.path.join(fd, n))]
            bad = [f for f in flds if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", f)]
            ctx.info("%-15s role=%-15s shape=%-8s featureType=%-12s Z=%s M=%s features=%s rels=%s %s" % (
                n, r, x.shapeType, x.featureType, x.hasZ, x.hasM, get_count(os.path.join(fd, n)),
                len(getattr(x, "relationshipClassNames", []) or []),
                ("ODD FIELD NAMES: %s" % bad) if bad else ""))
        except Exception as ex:
            ctx.warn("%s: cannot be described (%s)" % (n, ex))
    ctx.info("TRY NEXT: (1) run Tool 3 again with the Z snap tolerance field EMPTY; "
             "(2) in ArcCatalog right-click the dataset > New > Geometric Network and open 'Unavailable...' "
             "to see which class is refused and why.")
    ctx.info("--- END DIAGNOSTICS ---")


def preflight_geometry(fd, ctx):
    """Read-only: classes with empty / degenerate shapes make CreateGeometricNetwork fail with
    'The operation was attempted on an empty geometry'. Returns {class: [(oid, why), ...]}."""
    bad = {}
    for n, g, r, sh in FC_SPEC:
        found = []
        cur = arcpy.da.SearchCursor(os.path.join(fd, n), ["OID@", "SHAPE@"])
        try:
            for oid, geo in cur:
                try:
                    if geo is None or geo.pointCount == 0:
                        found.append((oid, "empty geometry"))
                    elif sh == "Polyline" and (geo.pointCount < 2 or geo.length == 0):
                        found.append((oid, "zero-length line"))
                except Exception:
                    found.append((oid, "unreadable geometry"))
        finally:
            del cur
        if found:
            bad[n] = found
    return bad


def build_network(fd, name, ztol, ctx):
    """CreateGeometricNetwork with fall-backs for ERROR 000020 (class names not resolved):
    1) bare names with the workspace set to the dataset, 2) quoted full paths,
    3) quoted full paths with forward slashes. Snapping stays OFF (empty tolerance)."""
    bare = network_roles_string()
    full = ";".join("'%s' %s NO" % (os.path.join(fd, n), r) for n, g, r, sh in FC_SPEC)
    fwd = full.replace("\\", "/")
    ctx.info("Roles: " + bare)
    if ztol:
        ctx.warn("Z connectivity is ON (tolerance %s): a junction whose elevation differs from the line it touches by "
                 "more than that will NOT connect and is listed in the build errors table as error 16. Leave the Z box "
                 "empty unless elevation really must decide connectivity." % ztol)
    ctx.info("Snapping: NONE | Z connectivity: %s | existing enabled values: PRESERVED"
             % (("tolerance %s" % ztol) if ztol else "off (XY only)"))
    z = ztol if ztol else "#"
    old_ws = arcpy.env.workspace
    last = None
    try:
        for label, roles, ws in (("bare names, workspace = dataset", bare, fd),
                                 ("full quoted paths", full, old_ws),
                                 ("full quoted paths, forward slashes", fwd, old_ws)):
            try:
                arcpy.env.workspace = ws
                ctx.info("Attempt: " + label)
                arcpy.CreateGeometricNetwork_management(fd, name, roles, "#", "#", "#", z, "PRESERVE_ENABLED")
                return
            except arcpy.ExecuteError as ex:
                last = ex
                if "000020" not in str(ex):
                    ctx.err("ArcGIS refused the build. This is a data or database problem, not a naming problem. Its messages:")
                    for ln in arcpy.GetMessages(2).splitlines():
                        ctx.err("  " + ln)
                    diagnose_classes(fd, ctx)
                    raise
                first = str(ex).strip().splitlines()
                ctx.warn("Attempt failed (%s): %s" % (label, " | ".join(first[:2])))
                if find_network(fd, name):
                    ctx.warn("A network named %s now exists - stopping retries." % name)
                    return
        diagnose_classes(fd, ctx)
        ctx.err("All attempts failed. Plan B: copy the .gdb to a SHORT path with no spaces or commas "
                "(e.g. C:\\GIS\\AWA01.gdb) and run again.")
        raise last
    finally:
        arcpy.env.workspace = old_ws


def ensure_network(gdb, ds, network, ctx, ztol=None):
    fd = os.path.join(gdb, ds)
    missing = [n for n in ALL_NAMES if not arcpy.Exists(os.path.join(fd, n))]
    if missing:
        raise RuntimeError("Missing feature classes: %s. %s" % (
            ", ".join(missing), "Run tool 2 first." if MANAGED else "Check the dataset name."))
    existing = find_network(fd, network)
    if existing:
        ctx.info("Geometric network %s already exists - not recreated." % network)
        return existing
    for n in ALL_NAMES:
        ft = arcpy.Describe(os.path.join(fd, n)).featureType
        if ft != "Simple":
            raise RuntimeError("%s is already a network participant (featureType=%s). "
                               "Stopping so no other network is touched." % (n, ft))
    bad = preflight_geometry(fd, ctx)
    if bad:
        for n in sorted(bad):
            ctx.err("%s: %d feature(s) with a bad shape, e.g. OBJECTID %s" % (
                n, len(bad[n]), ", ".join("%s (%s)" % x for x in bad[n][:15])))
        raise RuntimeError("BLOCKED: some features have an empty or zero-length geometry, which makes ArcGIS stop "
                           "with 'The operation was attempted on an empty geometry'. Delete or redraw them "
                           "(listed above), then run again. Nothing was changed.")
    if not MANAGED:
        ctx.warn("Existing data is NOT snapped: line ends / junctions must already coincide "
                 "(within the Z tolerance if used) or they will not connect.")
    ctx.info("Creating geometric network %s" % network)
    build_network(fd, network, ztol, ctx)
    path = find_network(fd, network)
    if not path:
        raise RuntimeError("CreateGeometricNetwork finished but the network was not found.")
    ctx.info("Geometric network created: " + path)
    for loc in (gdb, fd):
        if arcpy.Exists(os.path.join(loc, network + "_BUILDERR")):
            ctx.warn("A %s_BUILDERR table was created - open it to see build errors." % network)
    return path


def write_rules_worksheet(folder, network, ctx):
    """No ArcPy tool exists in ArcGIS Desktop 10.8 for editing connectivity rules, so
    this writes an exact worksheet + step list for the supported manual workflow."""
    csv_path = os.path.join(folder, "Connectivity_Rules_Worksheet_%s.csv" % network)
    rows = []
    for edge, code, label, allowed in RULES:
        for j in JUNCTIONS:
            rows.append([edge, "" if code is None else code, label, j,
                         "YES" if j in allowed else "NO", "", ""])
    write_csv(csv_path, ["EDGE_CLASS", "SUBTYPE_CODE", "SUBTYPE_NAME", "JUNCTION_CLASS",
                         "RULE_ALLOWED", "DONE_IN_CATALOG (Y/N)", "TEST_RESULT"], rows)
    txt_path = os.path.join(folder, "Connectivity_Rules_Steps_%s.txt" % network)
    lines = [
        "CONNECTIVITY RULES - manual steps (ArcGIS Desktop 10.8.2)", "",
        "ArcPy / geoprocessing in 10.8 has no tool for editing geometric-network",
        "connectivity rules. Use the Geometric Network Properties dialog in ArcCatalog",
        "(or the Catalog window in ArcMap):", "",
        "1. Right-click %s (the network, under the dataset) > Properties." % network,
        "2. Open the Connectivity tab.",
        "3. Add Edge-Junction rules exactly as in the worksheet CSV:"]
    for edge, code, label, allowed in RULES:
        who = edge if code is None else "%s subtype %s %s" % (edge, code, label)
        lines.append("   - %s: allow %s" % (who, ", ".join(allowed)))
    if not LATERAL_ALLOWED:
        lines.append("   - %s: NO rule design has been defined yet - decide before configuring." % LATERALS)
    lines += [
        "4. Do NOT set default junctions and do NOT set cardinality for now.",
        "5. Do NOT create edge-edge rules.",
        "6. OK / Apply, then test in ArcMap (Editor, geometric-network-aware edit session).",
        "", "Reminder: a rule only PERMITS a connection. Connectivity itself comes from",
        "geometric coincidence of junction and edge end / vertex. Rules are enforced",
        "when features are edited and validated in ArcMap, not by this toolbox.",
        "Dialog wording can differ slightly - if a label differs, stop and tell me."]
    f = open(txt_path, "w")
    try:
        f.write("\n".join(lines) + "\n")
    finally:
        f.close()
    ctx.info("Connectivity worksheet: " + csv_path)
    ctx.info("Connectivity steps:     " + txt_path)
    return csv_path, txt_path


# ----------------------------------------------------------------------------
# Audit (structure) - returns list of rows
# ----------------------------------------------------------------------------
def audit_structure(gdb, ds, network, ctx):
    rows = []

    def add(section, item, expected, actual, status):
        rows.append([section, item, expected, actual, status])

    if not arcpy.Exists(gdb):
        add("Geodatabase", "exists", "yes", "no", "FAIL")
        return rows
    wt = arcpy.Describe(gdb).workspaceType
    add("Geodatabase", "workspace type", "LocalDatabase", wt, "PASS" if wt == "LocalDatabase" else "WARN")
    try:
        dsets = arcpy.ListDatasets("*", "Feature") or []
    except Exception:
        dsets = []
    add("Geodatabase", "existing feature datasets (info only, never modified)", "-", ", ".join(dsets), "INFO")
    fd = os.path.join(gdb, ds)
    if not arcpy.Exists(fd):
        add("Dataset", ds, "exists", "missing", "FAIL")
        return rows
    sr = arcpy.Describe(fd).spatialReference
    add("Dataset", "spatial reference", "EPSG:%d" % SR_EPSG, "%s (%s)" % (sr.name, sr.factoryCode),
        "PASS" if sr.factoryCode == SR_EPSG else "FAIL")

    gn_path = find_network(fd, network)
    add("Network", network, "exists in " + ds, "found" if gn_path else "missing", "PASS" if gn_path else "FAIL")
    gn_members = []
    if gn_path:
        gn_members = [n.lower() for n in arcpy.Describe(gn_path).featureClassNames]

    for name, geom, role, shape in FC_SPEC:
        fc = os.path.join(fd, name)
        if not arcpy.Exists(fc):
            add(name, "exists", "yes", "no", "FAIL")
            continue
        d = arcpy.Describe(fc)
        add(name, "geometry type", shape, d.shapeType, "PASS" if d.shapeType == shape else "FAIL")
        add(name, "feature count", "-", get_count(fc), "INFO")
        fields = dict((f.name.upper(), f) for f in arcpy.ListFields(fc))
        for fname, ftype, flen, dtype in expected_fields(name):
            f = fields.get(fname.upper())
            if f is None:
                add(name, "field " + fname, dtype, "missing", "FAIL")
                continue
            ok = (f.type == dtype) and (not flen or f.length == flen)
            add(name, "field " + fname, "%s%s" % (dtype, " (%d)" % flen if flen else ""),
                "%s%s" % (f.type, " (%d)" % f.length if f.type == "String" else ""),
                "PASS" if ok else "FAIL")
        if name == LATERALS and SUBTYPES:
            st = arcpy.da.ListSubtypes(fc)
            sf = ""
            for c in st:
                sf = st[c].get("SubtypeField", "") or sf
            add(name, "subtype field", SUBTYPE_FIELD, sf or "none",
                "PASS" if sf.upper() == SUBTYPE_FIELD else "FAIL")
            for code in sorted(SUBTYPES):
                nm = st[code]["Name"] if code in st else "missing"
                add(name, "subtype %d" % code, SUBTYPES[code], nm, "PASS" if nm == SUBTYPES[code] else "FAIL")
        if gn_path:
            member = name.lower() in gn_members
            add(name, "participates in " + network, "yes", "yes" if member else "no",
                "PASS" if member else "FAIL")
            ft = str(d.featureType)
            exp = {"SIMPLE_JUNCTION": "SimpleJunction", "SIMPLE_EDGE": "SimpleEdge",
                   "COMPLEX_EDGE": "ComplexEdge"}[role]
            add(name, "network role (featureType)", exp, ft, "PASS" if ft.lower() == exp.lower() else "REVIEW")
            en = None
            for k in fields:
                if k == "ENABLED":
                    en = fields[k].name
            if en is None:
                add(name, "ENABLED field", "present", "missing", "FAIL")
            else:
                bad = 0
                cur = arcpy.da.SearchCursor(fc, [en], "%s = 0" % en)
                try:
                    for r in cur:
                        bad += 1
                finally:
                    del cur
                add(name, "ENABLED = 0 count", "0", bad, "PASS" if bad == 0 else "WARN")
    return rows


# ----------------------------------------------------------------------------
# Geometry analysis (pure python, nothing is edited)
# ----------------------------------------------------------------------------
def _cell(x, y, size):
    return (int(math.floor(x / size)), int(math.floor(y / size)))


class PointIndex(object):
    def __init__(self, size):
        self.size = size
        self.d = {}

    def add(self, item):  # item = (fc, oid, x, y, ...)
        self.d.setdefault(_cell(item[2], item[3], self.size), []).append(item)

    def near(self, x, y, tol):
        cx, cy = _cell(x, y, self.size)
        out = []
        t2 = tol * tol
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for it in self.d.get((cx + i, cy + j), ()):
                    dx = it[2] - x
                    dy = it[3] - y
                    if dx * dx + dy * dy <= t2:
                        out.append(it)
        return out


def seg_dist(px, py, x1, y1, x2, y2):
    dx = x2 - x1
    dy = y2 - y1
    L2 = dx * dx + dy * dy
    if L2 == 0:
        t = 0.0
    else:
        t = ((px - x1) * dx + (py - y1) * dy) / L2
        t = max(0.0, min(1.0, t))
    qx = x1 + t * dx
    qy = y1 + t * dy
    return math.hypot(px - qx, py - qy), qx, qy


class SegIndex(object):
    def __init__(self, size, pad):
        self.size = size
        self.pad = pad
        self.d = {}
        self.segs = []

    def add(self, edge_i, x1, y1, x2, y2):
        sid = len(self.segs)
        self.segs.append((edge_i, x1, y1, x2, y2))
        c1 = _cell(min(x1, x2) - self.pad, min(y1, y2) - self.pad, self.size)
        c2 = _cell(max(x1, x2) + self.pad, max(y1, y2) + self.pad, self.size)
        for i in range(c1[0], c2[0] + 1):
            for j in range(c1[1], c2[1] + 1):
                self.d.setdefault((i, j), []).append(sid)

    def candidates(self, x, y):
        return self.d.get(_cell(x, y, self.size), ())

    def near(self, x, y, radius):
        out = []
        seen = set()
        for sid in self.candidates(x, y):
            if sid in seen:
                continue
            seen.add(sid)
            e, x1, y1, x2, y2 = self.segs[sid]
            d, qx, qy = seg_dist(x, y, x1, y1, x2, y2)
            if d <= radius:
                out.append((e, d, qx, qy, sid))
        return out


def tag_boundaries(findings, fd, ctx):
    """Adds the Krooki boundary each finding falls in (read-only). Returns the number of boundaries read."""
    path = os.path.join(fd, KROOKI_CLASS)
    if not arcpy.Exists(path):
        path = os.path.join(os.path.dirname(fd), KROOKI_CLASS)
        if not arcpy.Exists(path):
            ctx.info("%s not found in the dataset or the geodatabase - boundary tagging skipped." % KROOKI_CLASS)
            return 0
    d = arcpy.Describe(path)
    if d.shapeType != "Polygon":
        ctx.warn("%s is not a polygon class - boundary tagging skipped." % KROOKI_CLASS)
        return 0
    flds = dict((f.name.upper(), f) for f in arcpy.ListFields(path))
    lab = None
    for n in KROOKI_NAME_FIELDS:
        if n in flds and flds[n].type == "String":
            lab = flds[n].name
            break
    if lab is None:
        for f in arcpy.ListFields(path):
            if f.type == "String" and f.name.upper() not in ("SHAPE", "SHAPE_LENGTH", "SHAPE_AREA"):
                lab = f.name
                break
    ctx.info("Krooki boundaries: label field = %s" % (lab or "(none - using OBJECTID)"))
    polys = []
    cur = arcpy.da.SearchCursor(path, ["OID@", "SHAPE@"] + ([lab] if lab else []))
    try:
        for r in cur:
            if r[1] is None:
                continue
            label = (u"%s" % r[2]).strip() if lab and r[2] not in (None, "") else "OID %s" % r[0]
            e = r[1].extent
            polys.append((label, r[1], e.XMin, e.XMax, e.YMin, e.YMax))
    finally:
        del cur
    sr = d.spatialReference
    for fnd in findings:
        try:
            x, y = float(fnd["X"]), float(fnd["Y"])
        except (TypeError, ValueError):
            fnd["KROOKI"] = ""
            continue
        pg = None
        hits = []
        for label, g, x0, x1, y0, y1 in polys:
            if x < x0 or x > x1 or y < y0 or y > y1:
                continue
            if pg is None:
                pg = arcpy.PointGeometry(arcpy.Point(x, y), sr)
            if not g.disjoint(pg):
                hits.append(label)
        fnd["KROOKI"] = "; ".join(hits) if hits else "(outside all boundaries)"
    ctx.info("Tagged %d findings against %d Krooki boundaries." % (len(findings), len(polys)))
    return len(polys)


def krooki_report(findings, ctx):
    tagged = [f for f in findings if f.get("KROOKI")]
    if not tagged:
        return
    by = {}
    for f in tagged:
        if f["SEVERITY"] not in ("ERROR", "WARN"):
            continue
        for b in f["KROOKI"].split("; "):
            r = by.setdefault(b, {"ERROR": 0, "WARN": 0, "checks": {}})
            r[f["SEVERITY"]] += 1
            r["checks"][f["CHECK"]] = r["checks"].get(f["CHECK"], 0) + 1
    ctx.info("--- Errors and warnings inside each Krooki boundary ---")
    rows = []
    for b in sorted(by, key=lambda k: -(by[k]["ERROR"] * 1000 + by[k]["WARN"])):
        r = by[b]
        top = "; ".join("%s:%d" % (k, v) for k, v in sorted(r["checks"].items(), key=lambda kv: -kv[1]))
        ctx.info("  %-34s ERROR %-4d WARN %-4d  %s" % (b[:34], r["ERROR"], r["WARN"], top[:90]))
        rows.append([b, r["ERROR"], r["WARN"], r["ERROR"] + r["WARN"], top])
    if not rows:
        ctx.info("  none")
    folder = CUR_FOLDER[0]
    if folder and rows:
        p = os.path.join(folder, "Errors_by_Krooki_%s.csv" % now_tag())
        write_csv(p, ["KROOKI", "ERRORS", "WARNINGS", "TOTAL", "BY_CHECK"], rows)
        ctx.info("Per-boundary summary: " + p)


def analyze(gdb, ds, tol, ctx, search=1.0):
    """Read-only geometry/connectivity analysis. Returns (findings, stats)."""
    fd = os.path.join(gdb, ds)
    findings = []
    stats = {}
    pad = max(tol, search)

    def add(check, sev, fc, oid, x, y, detail, action="", nx="", ny=""):
        findings.append({"CHECK": check, "SEVERITY": sev, "FEATURE_CLASS": fc, "OBJECTID": oid,
                         "X": x, "Y": y, "DETAIL": detail, "PROPOSED_ACTION": action,
                         "NEW_X": nx, "NEW_Y": ny, "APPROVED": "", "KROOKI": ""})

    # ---- junctions
    jitems = []
    jidx = PointIndex(max(tol * 2.0, 1.0))
    for name in JUNCTIONS:
        path = os.path.join(fd, name)
        if not arcpy.Exists(path):
            ctx.warn("%s not found - skipped." % name)
            continue
        n = 0
        cur = arcpy.da.SearchCursor(path, ["OID@", "SHAPE@XY"])
        try:
            for oid, xy in cur:
                n += 1
                if xy is None or xy[0] is None or xy[0] != xy[0]:
                    add("EMPTY_GEOMETRY", "ERROR", name, oid, "", "", "Junction has no geometry")
                    continue
                it = (name, oid, xy[0], xy[1])
                jitems.append(it)
                jidx.add(it)
        finally:
            del cur
        stats[name] = n

    # ---- edges
    edges = []
    for name in (MAINS, LATERALS):
        path = os.path.join(fd, name)
        if not arcpy.Exists(path):
            ctx.warn("%s not found - skipped." % name)
            continue
        fields = ["OID@", "SHAPE@"]
        has_code = False
        if name == LATERALS and SUBTYPES:
            has_code = any(f.name.upper() == SUBTYPE_FIELD for f in arcpy.ListFields(path))
            if has_code:
                fields.append(SUBTYPE_FIELD)
        n = 0
        cur = arcpy.da.SearchCursor(path, fields)
        try:
            for row in cur:
                n += 1
                oid, g = row[0], row[1]
                code = row[2] if has_code else None
                if g is None:
                    add("EMPTY_GEOMETRY", "ERROR", name, oid, "", "", "Edge has no geometry")
                    continue
                parts = []
                for part in g:
                    pts = [(p.X, p.Y) for p in part if p is not None]
                    if len(pts) > 1:
                        parts.append(pts)
                if not parts:
                    add("EMPTY_GEOMETRY", "ERROR", name, oid, "", "", "Edge has no usable vertices")
                    continue
                edges.append({"fc": name, "oid": oid, "parts": parts, "code": code,
                              "p0": parts[0][0], "p1": parts[-1][-1]})
        finally:
            del cur
        stats[name] = n

    sidx = SegIndex(max(pad * 2.0, 10.0), pad)
    eidx = PointIndex(max(pad * 2.0, 1.0))
    for i, e in enumerate(edges):
        for pts in e["parts"]:
            for k in range(len(pts) - 1):
                sidx.add(i, pts[k][0], pts[k][1], pts[k + 1][0], pts[k + 1][1])
        eidx.add((e["fc"], e["oid"], e["p0"][0], e["p0"][1], i, "START"))
        eidx.add((e["fc"], e["oid"], e["p1"][0], e["p1"][1], i, "END"))

    # ---- J1 / J2 : junction connectivity
    for fc, oid, x, y in jitems:
        near_main = [s for s in sidx.near(x, y, tol) if edges[s[0]]["fc"] == MAINS]
        near_lat_end = [e for e in eidx.near(x, y, tol) if e[0] == LATERALS]
        if near_main or near_lat_end:
            continue
        lat_inside = [s for s in sidx.near(x, y, tol) if edges[s[0]]["fc"] == LATERALS]
        if lat_inside:
            add("JUNCTION_ON_LATERAL_INTERIOR", "WARN", fc, oid, x, y,
                "Junction lies along a simple-edge lateral, not at its end - will NOT connect.")
            continue
        # propose nearest legal location within 'search'
        best = None
        for s in sidx.near(x, y, search):
            if edges[s[0]]["fc"] == MAINS and (best is None or s[1] < best[0]):
                best = (s[1], s[2], s[3], "main %s" % edges[s[0]]["oid"])
        for e in eidx.near(x, y, search):
            if e[0] == LATERALS:
                d = math.hypot(e[2] - x, e[3] - y)
                if best is None or d < best[0]:
                    best = (d, e[2], e[3], "lateral %s end" % e[1])
        if best:
            add("DISCONNECTED_JUNCTION", "ERROR", fc, oid, x, y,
                "No edge within %.4g; nearest candidate %s at %.4f." % (tol, best[3], best[0]),
                "MOVE_POINT", round(best[1], 6), round(best[2], 6))
        else:
            add("DISCONNECTED_JUNCTION", "ERROR", fc, oid, x, y,
                "No edge within %.4g (nothing within search distance %.4g either)." % (tol, search))

    # ---- E1/E2 : edge ends
    for i, e in enumerate(edges):
        dangling = 0
        for which, p in (("START", e["p0"]), ("END", e["p1"])):
            if jidx.near(p[0], p[1], tol):
                continue
            others = [o for o in eidx.near(p[0], p[1], tol) if o[4] != i]
            if others:
                add("EDGE_END_MEETS_EDGE_ONLY", "INFO", e["fc"], e["oid"], p[0], p[1],
                    "%s meets another edge end with no junction feature (orphan junction)." % which)
                continue
            inside = [s for s in sidx.near(p[0], p[1], tol) if s[0] != i]
            if inside:
                add("EDGE_END_ON_EDGE_INTERIOR_NO_JUNCTION", "WARN", e["fc"], e["oid"], p[0], p[1],
                    "%s lies on another edge but there is no junction - not connected." % which)
                continue
            dangling += 1
            add("DANGLING_EDGE_END", "WARN", e["fc"], e["oid"], p[0], p[1],
                "%s of edge has no junction or edge within %.4g." % (which, tol))
        if dangling == 2:
            add("ISOLATED_EDGE", "ERROR", e["fc"], e["oid"], e["p0"][0], e["p0"][1],
                "Both ends are unconnected.")

    # ---- R1 : lateral ends vs rules (geometry-based rule compliance preview)
    for i, e in enumerate(edges):
        if e["fc"] != LATERALS or not LATERAL_ALLOWED:
            continue
        code = e["code"]
        if code not in LATERAL_ALLOWED:
            add("LATERAL_SUBTYPE_MISSING", "WARN", e["fc"], e["oid"], e["p0"][0], e["p0"][1],
                "LATERAL_CODE is %s (expected 1 or 2) - rules cannot be checked." % code)
            continue
        for which, p in (("START", e["p0"]), ("END", e["p1"])):
            for j in jidx.near(p[0], p[1], tol):
                if j[0] not in LATERAL_ALLOWED[code]:
                    add("RULE_VIOLATION", "ERROR", e["fc"], e["oid"], p[0], p[1],
                        "%s subtype %s touches %s (OID %s) which the rules do not allow."
                        % (which, SUBTYPES[code], j[0], j[1]))

    # ---- T : tapping points
    for fc, oid, x, y in jitems:
        if fc != LATERAL_POINTS:
            continue
        mains = set(s[0] for s in sidx.near(x, y, tol) if edges[s[0]]["fc"] == MAINS)
        lat_ends = [o for o in eidx.near(x, y, tol) if o[0] == LATERALS]
        if not mains:
            add("TAPPING_POINT_NOT_ON_MAIN", "ERROR", fc, oid, x, y,
                "Lateral point is not on any main within %.4g." % tol)
        if len(lat_ends) != 1:
            add("TAPPING_POINT_LATERAL_COUNT", "WARN", fc, oid, x, y,
                "Expected exactly 1 lateral end at a tapping point, found %d." % len(lat_ends))

    # ---- D1 duplicate junctions
    for k, it in enumerate(jitems):
        for o in jidx.near(it[2], it[3], tol):
            if (o[0], o[1]) != (it[0], it[1]) and jitems.index(o) < k:
                add("DUPLICATE_JUNCTION", "WARN", it[0], it[1], it[2], it[3],
                    "Same location as %s OID %s." % (o[0], o[1]))
                break

    # ---- D2 duplicate edges
    keys = {}
    q = max(tol, 1e-6)
    for i, e in enumerate(edges):
        flat = []
        for pts in e["parts"]:
            flat.extend(pts)
        a = tuple((int(round(x / q)), int(round(y / q))) for x, y in flat)
        key = min(a, a[::-1])
        if key in keys:
            o = edges[keys[key]]
            add("DUPLICATE_EDGE", "ERROR", e["fc"], e["oid"], e["p0"][0], e["p0"][1],
                "Identical geometry to %s OID %s." % (o["fc"], o["oid"]))
        else:
            keys[key] = i

    # ---- D3 overlapping edges (one segment lying on another)
    pairs = set()
    for sid, (ei, x1, y1, x2, y2) in enumerate(sidx.segs):
        if math.hypot(x2 - x1, y2 - y1) <= 3 * tol:
            continue
        mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        for ej, d, qx, qy, sj in sidx.near(mx, my, tol):
            if ej == ei:
                continue
            _, x3, y3, x4, y4 = sidx.segs[sj]
            d1 = seg_dist(x1, y1, x3, y3, x4, y4)[0]
            d2 = seg_dist(x2, y2, x3, y3, x4, y4)[0]
            if d1 <= tol and d2 <= tol:
                key = (min(ei, ej), max(ei, ej))
                if key not in pairs:
                    pairs.add(key)
                    a, b = edges[ei], edges[ej]
                    add("OVERLAPPING_EDGES", "WARN", a["fc"], a["oid"], mx, my,
                        "A segment lies on %s OID %s." % (b["fc"], b["oid"]))

    stats["edges_total"] = len(edges)
    stats["junctions_total"] = len(jitems)
    ctx.info("Analysis done: %d junctions, %d edges, %d findings." % (len(jitems), len(edges), len(findings)))
    try:
        tag_boundaries(findings, fd, ctx)
    except Exception as ex:
        ctx.warn("Krooki boundary tagging failed (%s) - findings are still valid." % ex)
    return findings, stats


def finding_rows(findings, only=None):
    rows = []
    for f in findings:
        if only and f["CHECK"] not in only:
            continue
        rows.append([f[h] for h in FINDING_HEADER])
    return rows


def summarize(findings, ctx):
    counts = {}
    for f in findings:
        k = (f["CHECK"], f["SEVERITY"])
        counts[k] = counts.get(k, 0) + 1
    if not counts:
        ctx.info("No findings.")
    for k in sorted(counts):
        text = "  %-42s %-5s %d" % (k[0], k[1], counts[k])
        if k[1] == "ERROR":
            ctx.warn(text)
        else:
            ctx.info(text)
    krooki_report(findings, ctx)


def write_reports(folder, prefix, audit_rows, findings, stats, ctx):
    p1 = os.path.join(folder, prefix + "_summary.csv")
    p2 = os.path.join(folder, prefix + "_findings.csv")
    rows = []
    for name in ALL_NAMES:
        if name in stats:
            rows.append(["Feature count", name, "-", stats[name], "INFO"])
    rows += audit_rows
    errs = sum(1 for f in findings if f["SEVERITY"] == "ERROR")
    warns = sum(1 for f in findings if f["SEVERITY"] == "WARN")
    rows.append(["Connectivity analysis", "ERROR findings", "0", errs, "PASS" if errs == 0 else "FAIL"])
    rows.append(["Connectivity analysis", "WARN findings", "0", warns, "PASS" if warns == 0 else "WARN"])
    write_csv(p1, ["SECTION", "ITEM", "EXPECTED", "ACTUAL", "STATUS"], rows)
    write_csv(p2, FINDING_HEADER, finding_rows(findings))
    ctx.info("Summary report:  " + p1)
    ctx.info("Findings report: " + p2)
    return p1, p2


def run_tool(messages, params, tag, fn):
    gdb = val(params, "gdb")
    set_profile(val(params, "profile") or PROF_NAMA)
    folder = out_folder(params, gdb) if gdb else os.getcwd()
    CUR_FOLDER[0] = folder
    ctx = Ctx(messages, folder, tag)
    try:
        ctx.info("%s v%s - log: %s" % (tag, VERSION, ctx.log_path))
        fn(ctx, gdb, folder)
        ctx.info("Finished.")
    except Exception as ex:
        ctx.err("FAILED: %s" % ex)
        ctx.err(traceback.format_exc())
        raise
    finally:
        ctx.close()


# ----------------------------------------------------------------------------
# AUTO-FIX (tool 12): plan first (pure python, nothing edited), apply only after review
# ----------------------------------------------------------------------------
PLAN_HEADER = ["ACTION", "FEATURE_CLASS", "OBJECTID", "END", "OLD_X", "OLD_Y", "NEW_X", "NEW_Y",
               "NEW_Z", "DISTANCE", "STATUS", "DETAIL", "APPROVED"]


def geom_parts(geom):
    if geom is None:
        return []
    """Polyline -> list of parts, each a list of (x, y, z, m) tuples."""
    parts = []
    for part in geom:
        pts = []
        for pt in part:
            if pt is None:
                continue
            pts.append((pt.X, pt.Y, pt.Z, pt.M))
        if pts:
            parts.append(pts)
    return parts


def _lerp(a, b, t):
    if a is None or b is None:
        return None
    return a + (b - a) * t


def nearest_on_parts(parts, x, y):
    """-> (dist, qx, qy, part_i, seg_i, along) of the nearest point on the line, or None."""
    best = None
    for pi, part in enumerate(parts):
        cum = 0.0
        for si in range(len(part) - 1):
            x1, y1 = part[si][0], part[si][1]
            x2, y2 = part[si + 1][0], part[si + 1][1]
            d, qx, qy = seg_dist(x, y, x1, y1, x2, y2)
            if best is None or d < best[0]:
                best = (d, qx, qy, pi, si, cum + math.hypot(qx - x1, qy - y1))
            cum += math.hypot(x2 - x1, y2 - y1)
    return best


def parts_length(parts):
    total = 0.0
    for part in parts:
        for i in range(len(part) - 1):
            total += math.hypot(part[i + 1][0] - part[i][0], part[i + 1][1] - part[i][1])
    return total


def z_at(part, si, qx, qy):
    a, b = part[si], part[si + 1]
    seglen = math.hypot(b[0] - a[0], b[1] - a[1])
    t = (math.hypot(qx - a[0], qy - a[1]) / seglen) if seglen > 0 else 0.0
    return _lerp(a[2], b[2], t)


def move_end_parts(parts, which, nx, ny, nz):
    if which == "START":
        p = parts[0][0]
        parts[0][0] = (nx, ny, nz if nz is not None else p[2], p[3])
    else:
        p = parts[-1][-1]
        parts[-1][-1] = (nx, ny, nz if nz is not None else p[2], p[3])


def _dedupe(piece):
    out = [piece[0]]
    for p in piece[1:]:
        if abs(p[0] - out[-1][0]) > 1e-9 or abs(p[1] - out[-1][1]) > 1e-9:
            out.append(p)
    return out


def split_part(part, cuts):
    """cuts: list of (seg_i, qx, qy, along). Returns list of vertex lists (pieces)."""
    cuts = sorted(cuts, key=lambda c: c[3])
    pieces = []
    cur = [part[0]]
    ci = 0
    for si in range(len(part) - 1):
        a, b = part[si], part[si + 1]
        while ci < len(cuts) and cuts[ci][0] == si:
            qx, qy = cuts[ci][1], cuts[ci][2]
            seglen = math.hypot(b[0] - a[0], b[1] - a[1])
            t = (math.hypot(qx - a[0], qy - a[1]) / seglen) if seglen > 0 else 0.0
            p = (qx, qy, _lerp(a[2], b[2], t), _lerp(a[3], b[3], t))
            cur.append(p)
            pieces.append(cur)
            cur = [p]
            ci += 1
        cur.append(b)
    pieces.append(cur)
    return [_dedupe(pc) for pc in pieces]


def insert_vertex(parts, pi, si, x, y, qx, qy):
    """Insert a vertex at (x, y) after vertex si of part pi; Z/M interpolated at the projection (qx, qy)."""
    part = parts[pi]
    a, b = part[si], part[si + 1]
    seglen = math.hypot(b[0] - a[0], b[1] - a[1])
    t = (math.hypot(qx - a[0], qy - a[1]) / seglen) if seglen > 0 else 0.0
    part.insert(si + 1, (x, y, _lerp(a[2], b[2], t), _lerp(a[3], b[3], t)))


def point_at_distance(part, dist):
    """(x, y, z) at distance `dist` along one part (z interpolated)."""
    cum = 0.0
    for i in range(len(part) - 1):
        a, b = part[i], part[i + 1]
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if cum + seg >= dist and seg > 0:
            f = (dist - cum) / seg
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, _lerp(a[2], b[2], f))
        cum += seg
    return (part[-1][0], part[-1][1], part[-1][2])


def build_polyline(parts, sr, has_z, has_m):
    arr = arcpy.Array()
    for part in parts:
        pa = arcpy.Array()
        for (x, y, z, m) in part:
            pa.add(arcpy.Point(x, y, z, m))
        arr.add(pa)
    return arcpy.Polyline(arr, sr, has_z, has_m)


WASHOUT_TYPE_FIELD = "CONTROL_VALVE_TYPE"
WASHOUT_END_MARGIN = 0.10     # a washout valve is never placed closer than this to an end of its lateral
WASHOUT_TEXT = "washout"      # matched (case-insensitive) in the lateral subtype name and the valve type text


def _subtype_names(path):
    field, names = None, {}
    try:
        for code, d in arcpy.da.ListSubtypes(path).items():
            if d.get("SubtypeField"):
                field = d["SubtypeField"]
            names[code] = d.get("Name") or ""
    except Exception:
        pass
    return (field or None), names


def _coded_text(domain):
    try:
        return dict((k, v) for k, v in domain.codedValues.items())
    except Exception:
        return {}


def washout_valve_oids(path, ctx):
    """OIDs of control valves whose CONTROL_VALVE_TYPE (domain description or raw value) contains 'washout'."""
    out = set()
    try:
        flds = dict((f.name.upper(), f) for f in arcpy.ListFields(path))
    except Exception:
        return out
    if WASHOUT_TYPE_FIELD not in flds:
        ctx.warn("Field %s not found on %s - the washout rule is skipped." % (WASHOUT_TYPE_FIELD, os.path.basename(path)))
        return out
    tf = flds[WASHOUT_TYPE_FIELD].name
    subf, subnames = _subtype_names(path)
    per, fdom = {}, {}
    try:
        for code, d in arcpy.da.ListSubtypes(path).items():
            fv = (d.get("FieldValues") or {}).get(tf)
            if fv and len(fv) > 1 and fv[1] is not None:
                per[code] = _coded_text(fv[1])
    except Exception:
        pass
    try:
        if flds[WASHOUT_TYPE_FIELD].domain:
            gdb = os.path.dirname(os.path.dirname(path))
            for dom in arcpy.da.ListDomains(gdb):
                if dom.name == flds[WASHOUT_TYPE_FIELD].domain:
                    fdom = _coded_text(dom)
    except Exception:
        pass
    fields = ["OID@", tf] + ([subf] if subf else [])
    cur = arcpy.da.SearchCursor(path, fields)
    try:
        for row in cur:
            raw = row[1]
            sc = row[2] if subf else None
            desc = None
            if sc in per and raw in per[sc]:
                desc = per[sc][raw]
            elif raw in fdom:
                desc = fdom[raw]
            if WASHOUT_TEXT in _s(desc if desc is not None else raw).lower():
                out.add(row[0])
    finally:
        del cur
    return out


def load_fix_inputs(fd, ctx):
    inp = {"edges": [], "points": [], "washout_valves": set()}
    for name in (MAINS, LATERALS):
        path = os.path.join(fd, name)
        if not arcpy.Exists(path):
            ctx.warn("Class %s not found - skipped." % name)
            continue
        subf, subnames = (_subtype_names(path) if name == LATERALS else (None, {}))
        fields = ["OID@", "SHAPE@"] + ([subf] if subf else [])
        cur = arcpy.da.SearchCursor(path, fields)
        try:
            for row in cur:
                if row[1] is None:
                    continue
                parts = geom_parts(row[1])
                if parts:
                    inp["edges"].append({"fc": name, "oid": row[0], "parts": parts,
                                         "sub": subnames.get(row[2], "") if subf else ""})
        finally:
            del cur
    for name in JUNCTIONS:
        path = os.path.join(fd, name)
        if not arcpy.Exists(path):
            continue
        cur = arcpy.da.SearchCursor(path, ["OID@", "SHAPE@"])
        try:
            for oid, g in cur:
                if g is None:
                    continue
                p = g.firstPoint
                inp["points"].append((name, oid, p.X, p.Y, p.Z))
        finally:
            del cur
        if name.endswith("Control_Valves"):
            for oid in washout_valve_oids(path, ctx):
                inp["washout_valves"].add((name, oid))
    ctx.info("Loaded %d edges and %d junction points (%d washout valves, %d washout laterals)." %
             (len(inp["edges"]), len(inp["points"]), len(inp["washout_valves"]),
              len([e for e in inp["edges"] if WASHOUT_TEXT in (e.get("sub") or "").lower()])))
    return inp


def _bbox(parts):
    xs = [p[0] for part in parts for p in part]
    ys = [p[1] for part in parts for p in part]
    return (min(xs), min(ys), max(xs), max(ys))


def _in_bbox(b, x, y, pad):
    return b[0] - pad <= x <= b[2] + pad and b[1] - pad <= y <= b[3] + pad


class EdgeIndex(object):
    """Grid index of edge bounding boxes (items are edge dicts)."""

    def __init__(self, cell=50.0):
        self.cell = float(cell)
        self.cells = {}
        self.big = []

    def add(self, item, bb):
        c = self.cell
        x0, x1 = int(math.floor(bb[0] / c)), int(math.floor(bb[2] / c))
        y0, y1 = int(math.floor(bb[1] / c)), int(math.floor(bb[3] / c))
        if (x1 - x0 + 1) * (y1 - y0 + 1) > 400:
            self.big.append((item, bb))
            return
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                self.cells.setdefault((cx, cy), []).append((item, bb))

    def near(self, x, y, r):
        c = self.cell
        seen = set()
        out = []
        for cx in range(int(math.floor((x - r) / c)), int(math.floor((x + r) / c)) + 1):
            for cy in range(int(math.floor((y - r) / c)), int(math.floor((y + r) / c)) + 1):
                for it, bb in self.cells.get((cx, cy), ()):
                    if id(it) in seen:
                        continue
                    seen.add(id(it))
                    if bb[0] - r <= x <= bb[2] + r and bb[1] - r <= y <= bb[3] + r:
                        out.append(it)
        for it, bb in self.big:
            if id(it) not in seen and bb[0] - r <= x <= bb[2] + r and bb[1] - r <= y <= bb[3] + r:
                out.append(it)
        return out


TAP_SEARCH = 26.0   # tapping points farther than this from every main are only counted


def plan_fixes(inp, tol, snap_tap, snap_end, opts, log=None):
    """Pure python (spatially indexed, fast on 100k+ features). Returns (rows, stats)."""
    def say(m):
        if log:
            log(m)

    rows = []
    stats = {"tap_dist": [], "tap_vec": [], "multi_lateral_taps": 0, "tap_far": 0,
             "washout_left": 0, "washout_moved": 0}

    def row(action, fc, oid, end, ox, oy, nx, ny, nz, dist, status, detail):
        rows.append([action, fc, oid, end, ox, oy,
                     "" if nx is None else nx, "" if ny is None else ny,
                     "" if nz is None else nz,
                     "" if dist is None else round(dist, 4), status, detail, ""])

    edges, pts = inp["edges"], inp["points"]
    main_idx, lat_idx, all_idx = EdgeIndex(), EdgeIndex(), EdgeIndex()
    for e in edges:
        e["bbox"] = _bbox(e["parts"])
        e["len"] = parts_length(e["parts"])
        all_idx.add(e, e["bbox"])
        (main_idx if e["fc"] == MAINS else lat_idx).add(e, e["bbox"])
    mains = [e for e in edges if e["fc"] == MAINS]
    lats = [e for e in edges if e["fc"] == LATERALS]
    pos = dict(((p[0], p[1]), [p[2], p[3], p[4]]) for p in pts)
    deleted = set()
    endpos = {}
    lend_idx = PointIndex(max(snap_end, snap_tap, tol, 1.0))
    for e in edges:
        s, t = e["parts"][0][0], e["parts"][-1][-1]
        endpos[(e["fc"], e["oid"], "START")] = [s[0], s[1], s[2]]
        endpos[(e["fc"], e["oid"], "END")] = [t[0], t[1], t[2]]
        if e["fc"] == LATERALS:
            lend_idx.add((e["fc"], e["oid"], s[0], s[1], s[2], "START"))
            lend_idx.add((e["fc"], e["oid"], t[0], t[1], t[2], "END"))
    moved_ends = set()
    cell = max(snap_end, snap_tap, tol, 1.0)

    # ---- 1 duplicate junctions (same class, same place): keep the lowest OBJECTID
    if opts.get("dups"):
        say("Looking for duplicate junctions ...")
        byfc = {}
        for p in pts:
            byfc.setdefault(p[0], []).append(p)
        for fc in sorted(byfc):
            idx = PointIndex(cell)
            for p in sorted(byfc[fc], key=lambda r: r[1]):
                near = idx.near(p[2], p[3], tol)
                if near:
                    deleted.add((fc, p[1]))
                    row("DELETE_DUPLICATE", fc, p[1], "", p[2], p[3], None, None, None, 0.0, "PLANNED",
                        "Same location as OBJECTID %s (kept). Attributes are saved to a CSV before deletion." % near[0][1])
                else:
                    idx.add(p)

    # ---- 1b washout rule: snap the washout valve onto its washout lateral (never closer than 0.10 to an end)
    #      AND split that lateral at the valve, so the valve becomes the end of both pieces (simple edges only
    #      connect at their ends). A valve that already sits at the end of a washout lateral is left alone.
    locked = set()
    if opts.get("washout") and inp.get("washout_valves"):
        say("Applying the washout-valve rule (snap onto the lateral and split the lateral at the valve) ...")
        for key in sorted(inp["washout_valves"]):
            if key in deleted or key not in pos:
                continue
            x, y, z = pos[key]
            cands = []
            for e in lat_idx.near(x, y, snap_end):
                if WASHOUT_TEXT not in (e.get("sub") or "").lower():
                    continue
                n = nearest_on_parts(e["parts"], x, y)
                if n is not None and n[0] <= snap_end:
                    cands.append((n, e))
            if not cands:
                continue
            ended = [e for (n, e) in cands if n[0] <= tol and (n[5] <= tol or n[5] >= e["len"] - tol)]
            if ended:                      # already split: a washout lateral ends exactly at the valve
                for e in ended:
                    locked.add(e["oid"])
                stats["washout_left"] += 1
                continue
            n, e = min(cands, key=lambda c: c[0][0])
            locked.add(e["oid"])
            along, total = n[5], e["len"]
            target = along
            if len(e["parts"]) == 1 and total > 2 * WASHOUT_END_MARGIN:
                target = min(max(along, WASHOUT_END_MARGIN), total - WASHOUT_END_MARGIN)
            if abs(target - along) <= 1e-9:
                nx, ny, nz = n[1], n[2], z_at(e["parts"][n[3]], n[4], n[1], n[2])
            else:
                nx, ny, nz = point_at_distance(e["parts"][0], target)
            dist = math.hypot(nx - x, ny - y)
            if dist > tol:
                stats["washout_moved"] += 1
                row("MOVE_POINT", key[0], key[1], "", x, y, nx, ny, nz, dist, "PLANNED",
                    "Washout rule: snap washout valve onto washout lateral %s OBJECTID %s, at least %.2f from "
                    "its ends (the lateral is split here next)." % (e["fc"], e["oid"], WASHOUT_END_MARGIN))
                pos[key] = [nx, ny, nz if nz is not None else z]
            else:
                stats["washout_left"] += 1
            if len(e["parts"]) == 1 and tol < target < total - tol:
                stats["washout_split"] = stats.get("washout_split", 0) + 1
                row("SPLIT_EDGE", e["fc"], e["oid"], "", nx, ny, nx, ny, None, 0.0, "PLANNED",
                    "Washout rule: split washout lateral at washout valve %s OBJECTID %s so the valve is the end "
                    "of both pieces." % (key[0], key[1]))
            else:
                row("REVIEW", e["fc"], e["oid"], "", nx, ny, None, None, None, None, "REVIEW",
                    "Washout valve %s OBJECTID %s: this lateral is multi-part or too short to split automatically "
                    "- split it by hand at the valve." % (key[0], key[1]))

    # ---- 2 tapping points that are slightly off their main
    if opts.get("taps") and mains:
        say("Checking tapping points against mains ...")
        for p in sorted([q for q in pts if q[0] == LATERAL_POINTS and (q[0], q[1]) not in deleted],
                        key=lambda r: r[1]):
            best = None
            for m in main_idx.near(p[2], p[3], TAP_SEARCH):
                n = nearest_on_parts(m["parts"], p[2], p[3])
                if n is not None and (best is None or n[0] < best[0][0]):
                    best = (n, m)
            ends_here = [q for q in lend_idx.near(p[2], p[3], tol)
                         if (q[0], q[1], q[5]) not in moved_ends]
            if best is None or best[0][0] > TAP_SEARCH:
                stats["tap_dist"].append(1e9)
                if len(ends_here) != 1:
                    stats["multi_lateral_taps"] += 1
                else:
                    stats["tap_far"] += 1
                continue
            n, m = best
            d = n[0]
            if d <= tol:
                continue
            stats["tap_dist"].append(d)
            if len(ends_here) != 1:
                stats["multi_lateral_taps"] += 1          # branch node of the lateral network: not a main tap
                continue
            nz = z_at(m["parts"][n[3]], n[4], n[1], n[2])
            if d > snap_tap:
                row("MOVE_POINT", p[0], p[1], "", p[2], p[3], n[1], n[2], nz, d, "SKIP_TOO_FAR",
                    "Nearest main is %.3f away (> %.3f)." % (d, snap_tap))
                continue
            stats["tap_vec"].append((n[1] - p[2], n[2] - p[3]))
            row("MOVE_POINT", p[0], p[1], "", p[2], p[3], n[1], n[2], nz, d, "PLANNED",
                "Snap tapping point onto %s OBJECTID %s." % (m["fc"], m["oid"]))
            pos[(p[0], p[1])] = [n[1], n[2], nz if nz is not None else p[4]]
            q = ends_here[0]
            endpos[(q[0], q[1], q[5])] = [n[1], n[2], nz]
            moved_ends.add((q[0], q[1], q[5]))
            row("MOVE_EDGE_END", q[0], q[1], q[5], p[2], p[3], n[1], n[2], nz, d, "PLANNED",
                "Lateral end follows its tapping point (%s OBJECTID %s)." % (p[0], p[1]))

    # ---- 3 junctions lying on the interior of a (simple edge) lateral -> split the lateral
    if opts.get("splits"):
        say("Looking for junctions on lateral interiors ...")
        cuts_by = {}
        for key in sorted(pos):
            if key in deleted:
                continue
            x, y, z = pos[key]
            for e in lat_idx.near(x, y, tol):
                if len(e["parts"]) != 1 or e["oid"] in locked:
                    continue
                n = nearest_on_parts(e["parts"], x, y)
                if n is None or n[0] > tol or n[5] <= tol or n[5] >= e["len"] - tol:
                    continue
                ent = cuts_by.setdefault(e["oid"], (e, []))
                if any(abs(n[5] - c[1]) <= tol for c in ent[1]):
                    continue
                ent[1].append((key, n[5], x, y, n[0]))
        for oid in sorted(cuts_by):
            e, cuts = cuts_by[oid]
            for c in sorted(cuts, key=lambda r: r[1]):
                row("SPLIT_EDGE", e["fc"], e["oid"], "", c[2], c[3], c[2], c[3], None, c[4], "PLANNED",
                    "Split lateral at %s OBJECTID %s so the junction becomes an end (simple edges only "
                    "connect at their ends)." % (c[0][0], c[0][1]))

    # ---- 3b junctions sitting on a complex edge (main) BETWEEN vertices: add a vertex so they connect
    if opts.get("vertices"):
        say("Looking for junctions between vertices on mains ...")
        vtol = min(max(tol / 2.0, 1e-6), 0.0005)
        vplan = {}
        for key in sorted(pos):
            if key in deleted:
                continue
            x, y, z = pos[key]
            for m in main_idx.near(x, y, tol):
                n = nearest_on_parts(m["parts"], x, y)
                if n is None or n[0] > tol:
                    continue
                if any(math.hypot(v[0] - x, v[1] - y) <= vtol for part in m["parts"] for v in part):
                    continue
                ent = vplan.setdefault(m["oid"], (m, []))
                if any(math.hypot(px - x, py - y) <= vtol for (px, py, k, dd) in ent[1]):
                    continue
                ent[1].append((x, y, key, n[0]))
        for oid in sorted(vplan):
            m, lst = vplan[oid]
            for (x, y, key, dd) in lst:
                row("ADD_VERTEX", m["fc"], m["oid"], "", x, y, x, y, None, dd, "PLANNED",
                    "Add a vertex on this main at %s OBJECTID %s (it sits between vertices, so it would not "
                    "connect). The line shape does not change." % (key[0], key[1]))

    # ---- 4 dangling edge ends: snap to the nearest junction / other edge end within snap_end
    if opts.get("ends"):
        say("Looking for dangling edge ends ...")
        jidx, eidx = PointIndex(cell), PointIndex(cell)
        for key, pp in pos.items():
            if key not in deleted:
                jidx.add((key[0], key[1], pp[0], pp[1], pp[2]))
        for key, ep in endpos.items():
            eidx.add((key[0], key[1], ep[0], ep[1], ep[2], key[2]))
        consumed = set()
        for e in sorted(edges, key=lambda r: (r["fc"], r["oid"])):
            if e["fc"] == LATERALS and e["oid"] in locked:
                continue
            for which in ("START", "END"):
                key = (e["fc"], e["oid"], which)
                if key in moved_ends or key in consumed:
                    continue
                x, y, z = endpos[key]
                if jidx.near(x, y, tol):
                    continue
                if [q for q in eidx.near(x, y, tol) if (q[0], q[1], q[5]) != key]:
                    continue
                on_edge = False
                for o in all_idx.near(x, y, tol):
                    if o is e:
                        continue
                    n = nearest_on_parts(o["parts"], x, y)
                    if n is not None and n[0] <= tol:
                        on_edge = True
                        break
                if on_edge:
                    row("REVIEW", e["fc"], e["oid"], which, x, y, None, None, None, None, "REVIEW",
                        "End lies on another edge but there is no junction there. Add a junction (manual).")
                    continue
                cj = jidx.near(x, y, snap_end)
                ce = [q for q in eidx.near(x, y, snap_end)
                      if not (q[0] == e["fc"] and q[1] == e["oid"]) and (q[0], q[1], q[5]) not in consumed]
                target = None
                if cj:
                    q = min(cj, key=lambda r: math.hypot(r[2] - x, r[3] - y))
                    target = ("junction %s OBJECTID %s" % (q[0], q[1]), q[2], q[3], q[4], None)
                elif ce:
                    q = min(ce, key=lambda r: math.hypot(r[2] - x, r[3] - y))
                    target = ("end of %s OBJECTID %s" % (q[0], q[1]), q[2], q[3], q[4], (q[0], q[1], q[5]))
                if target is None:
                    row("REVIEW", e["fc"], e["oid"], which, x, y, None, None, None, None, "REVIEW",
                        "Dangling end with nothing within %.3f. Real dead end, or a gap larger than the "
                        "snap distance." % snap_end)
                    continue
                dd = math.hypot(target[1] - x, target[2] - y)
                row("MOVE_EDGE_END", e["fc"], e["oid"], which, x, y, target[1], target[2], target[3], dd,
                    "PLANNED", "Snap dangling end to %s." % target[0])
                if target[4] is not None:
                    consumed.add(target[4])

    # a split at the very place an end is being snapped to would only create a zero-length piece
    ends_to = {}
    for r in rows:
        if r[0] == "MOVE_EDGE_END" and r[10] == "PLANNED":
            ends_to.setdefault((r[1], r[2]), []).append((r[6], r[7]))
    kept = []
    for r in rows:
        if r[0] == "SPLIT_EDGE" and any(math.hypot(r[6] - nx, r[7] - ny) <= max(tol, 0.001) * 2
                                         for (nx, ny) in ends_to.get((r[1], r[2]), [])):
            continue
        kept.append(r)
    rows[:] = kept
    say("Plan built: %d rows." % len(rows))
    return rows, stats


def _fmt_hist(dists):
    bins = [0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 25.0]
    out = []
    prev = 0.0
    for b in bins:
        n = len([d for d in dists if prev < d <= b])
        out.append("  %5.2f - %5.2f m : %d" % (prev, b, n))
        prev = b
    out.append("  > %5.2f m        : %d" % (prev, len([d for d in dists if d > prev])))
    return out


def report_plan(rows, stats, ctx):
    counts = {}
    for r in rows:
        counts[(r[0], r[10])] = counts.get((r[0], r[10]), 0) + 1
    if not counts:
        ctx.info("Nothing to fix with the selected options.")
    for k in sorted(counts):
        ctx.info("  %-18s %-13s %d" % (k[0], k[1], counts[k]))
    if stats.get("washout_left") or stats.get("washout_moved") or stats.get("washout_split"):
        ctx.info("Washout rule: %d washout valve(s) snapped onto their lateral, %d already in place or already "
                 "split (left unchanged); %d washout lateral(s) planned to be split at their valve." %
                 (stats.get("washout_moved", 0), stats.get("washout_left", 0), stats.get("washout_split", 0)))
    td = stats.get("tap_dist") or []
    if td:
        ctx.info("Distance from Lateral_Points that are not on a main to the nearest main:")
        for line in _fmt_hist(td):
            ctx.info(line)
        ctx.info("Lateral_Points with 0 or 2+ lateral ends (kept, not moved): %d" % stats["multi_lateral_taps"])
        ctx.info("Lateral_Points with 1 lateral end but more than %.0f m from any main: %d (not listed)" %
                 (TAP_SEARCH - 1, stats.get("tap_far", 0)))
    tv = stats.get("tap_vec") or []
    if len(tv) >= 10:
        mx = sum(v[0] for v in tv) / len(tv)
        my = sum(v[1] for v in tv) / len(tv)
        sx = math.sqrt(sum((v[0] - mx) ** 2 for v in tv) / len(tv))
        sy = math.sqrt(sum((v[1] - my) ** 2 for v in tv) / len(tv))
        if math.hypot(mx, my) > 2 * max(math.hypot(sx, sy), 1e-9):
            ctx.warn("The planned tap moves are all in nearly the same direction (average shift %.3f, %.3f). "
                     "That suggests the points and the mains are offset from each other, not individual "
                     "digitising slips. Check this before applying." % (mx, my))


def _chunks(seq, n=300):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


class _Throttle(object):
    """Shows the first few 'skipped' warnings and counts the rest (one summary line instead of hundreds)."""
    KEYS = ("changed since the plan", "no geometry")

    def __init__(self, ctx, show=5):
        self.ctx, self.show, self.n = ctx, show, 0

    def warn(self, text):
        if any(k in text for k in self.KEYS):
            self.n += 1
            if self.n <= self.show:
                self.ctx.warn(text)
            return
        self.ctx.warn(text)

    def info(self, text):
        self.ctx.info(text)

    def err(self, text):
        self.ctx.err(text)

    def flush(self):
        if self.n > self.show:
            self.ctx.warn("... and %d more rows skipped (see the AutoFix_Skipped CSV)." % (self.n - self.show))


def apply_fix_plan(gdb, ds, plan_rows, tol, folder, tag, ctx):
    ctx = _Throttle(ctx)
    fd = os.path.join(gdb, ds)
    todo = [r for r in plan_rows if r.get("STATUS", "").upper() == "PLANNED"
            and r.get("APPROVED", "").strip().upper() != "NO"]
    ctx.info("%d approved PLANNED actions (rows with APPROVED = NO are skipped)." % len(todo))
    if not todo:
        return
    dels, pmoves, emoves, splits, verts = {}, {}, {}, {}, {}

    def num(v):
        return float(v) if str(v).strip() != "" else None

    for r in todo:
        fc, oid, act = r["FEATURE_CLASS"], int(r["OBJECTID"]), r["ACTION"].upper()
        if act == "DELETE_DUPLICATE" and fc in JUNCTIONS:
            dels.setdefault(fc, set()).add(oid)
        elif act == "MOVE_POINT" and fc in JUNCTIONS:
            pmoves.setdefault(fc, {})[oid] = (num(r["OLD_X"]), num(r["OLD_Y"]), num(r["NEW_X"]),
                                              num(r["NEW_Y"]), num(r["NEW_Z"]))
        elif act == "MOVE_EDGE_END" and fc in (MAINS, LATERALS):
            emoves.setdefault(fc, {}).setdefault(oid, []).append(
                (r["END"].upper(), num(r["OLD_X"]), num(r["OLD_Y"]), num(r["NEW_X"]), num(r["NEW_Y"]),
                 num(r["NEW_Z"])))
        elif act == "ADD_VERTEX" and fc == MAINS:
            verts.setdefault(fc, {}).setdefault(oid, []).append((num(r["NEW_X"]), num(r["NEW_Y"])))
        elif act == "SPLIT_EDGE" and fc == LATERALS:
            splits.setdefault(fc, {}).setdefault(oid, []).append((num(r["NEW_X"]), num(r["NEW_Y"])))
        else:
            ctx.warn("Row skipped (unsupported): %s %s %s" % (act, fc, oid))

    def oid_where(oidf, oids):
        return "%s IN (%s)" % (oidf, ",".join(str(i) for i in sorted(oids)))

    done = {"deleted": 0, "points": 0, "ends": 0, "splits": 0, "vertices": 0, "skipped": 0}
    log_rows = []
    edit = arcpy.da.Editor(gdb)
    edit.startEditing(False, False)
    edit.startOperation()
    ok = False
    try:
        # -- delete duplicates (attributes saved first)
        for fc, oids in sorted(dels.items()):
            path = os.path.join(fd, fc)
            oidf = arcpy.Describe(path).OIDFieldName
            names = [f.name for f in arcpy.ListFields(path) if f.type != "Geometry"]
            saved = []
            for ch in _chunks(sorted(oids)):
                cur = arcpy.da.SearchCursor(path, names, oid_where(oidf, ch))
                try:
                    for rr in cur:
                        saved.append([fc] + list(rr))
                finally:
                    del cur
            write_csv(os.path.join(folder, "AutoFix_DeletedRecords_%s_%s.csv" % (fc, tag)),
                      ["FEATURE_CLASS"] + names, saved)
            for ch in _chunks(sorted(oids)):
                cur = arcpy.da.UpdateCursor(path, ["OID@"], oid_where(oidf, ch))
                try:
                    for rr in cur:
                        cur.deleteRow()
                        done["deleted"] += 1
                        log_rows.append(["DELETE_DUPLICATE", fc, rr[0], "DONE"])
                finally:
                    del cur
        # -- move junction points
        for fc, mv in sorted(pmoves.items()):
            path = os.path.join(fd, fc)
            d = arcpy.Describe(path)
            sr, hz = d.spatialReference, d.hasZ
            for ch in _chunks(sorted(mv.keys())):
                cur = arcpy.da.UpdateCursor(path, ["OID@", "SHAPE@"], oid_where(d.OIDFieldName, ch))
                try:
                    for rr in cur:
                        ox, oy, nx, ny, nz = mv[rr[0]]
                        if rr[1] is None:
                            done["skipped"] += 1
                            ctx.warn("%s OBJECTID %s has no geometry - skipped." % (fc, rr[0]))
                            log_rows.append(["MOVE_POINT", fc, rr[0], "SKIPPED (no geometry)"])
                            continue
                        p = rr[1].firstPoint
                        if abs(p.X - ox) > 0.001 or abs(p.Y - oy) > 0.001:
                            done["skipped"] += 1
                            ctx.warn("%s OBJECTID %s changed since the plan was made - skipped." % (fc, rr[0]))
                            log_rows.append(["MOVE_POINT", fc, rr[0], "SKIPPED (changed since plan)"])
                            continue
                        z = nz if nz is not None else p.Z
                        rr[1] = arcpy.PointGeometry(arcpy.Point(nx, ny, z), sr, hz)
                        cur.updateRow(rr)
                        done["points"] += 1
                        log_rows.append(["MOVE_POINT", fc, rr[0], "DONE"])
                finally:
                    del cur
        # -- edges: end moves and splits in one pass per class
        for fc in (MAINS, LATERALS):
            em = emoves.get(fc, {})
            sp = splits.get(fc, {})
            vt = verts.get(fc, {})
            oids = set(em.keys()) | set(sp.keys()) | set(vt.keys())
            if not oids:
                continue
            path = os.path.join(fd, fc)
            d = arcpy.Describe(path)
            sr, hz, hm = d.spatialReference, d.hasZ, d.hasM
            attr = []
            if sp:
                attr = [f.name for f in arcpy.ListFields(path)
                        if f.type not in ("OID", "Geometry") and f.editable
                        and f.name.upper() not in ("SHAPE_LENGTH", "SHAPE_AREA", "ENABLED")]
            fields = ["OID@", "SHAPE@"] + attr
            pending = []
            for ch in _chunks(sorted(oids)):
              cur = arcpy.da.UpdateCursor(path, fields, oid_where(d.OIDFieldName, ch))
              try:
                  for rr in cur:
                      oid = rr[0]
                      parts = geom_parts(rr[1])
                      if not parts:
                          done["skipped"] += 1
                          ctx.warn("%s OBJECTID %s has no geometry - skipped." % (fc, oid))
                          log_rows.append(["EDGE_FIX", fc, oid, "SKIPPED (no geometry)"])
                          continue
                      changed = False
                      for (which, ox, oy, nx, ny, nz) in em.get(oid, []):
                          cp = parts[0][0] if which == "START" else parts[-1][-1]
                          if abs(cp[0] - ox) > 0.001 or abs(cp[1] - oy) > 0.001:
                              done["skipped"] += 1
                              ctx.warn("%s OBJECTID %s %s changed since the plan - skipped." % (fc, oid, which))
                              log_rows.append(["MOVE_EDGE_END", fc, oid, "SKIPPED (changed since plan)"])
                              continue
                          move_end_parts(parts, which, nx, ny, nz)
                          done["ends"] += 1
                          changed = True
                          log_rows.append(["MOVE_EDGE_END", fc, oid, "DONE " + which])
                      for (vx, vy) in vt.get(oid, []):
                          n = nearest_on_parts(parts, vx, vy)
                          vtol = min(max(tol / 2.0, 1e-6), 0.0005)
                          if n is None or n[0] > max(tol, 0.001) * 2:
                              done["skipped"] += 1
                              log_rows.append(["ADD_VERTEX", fc, oid, "SKIPPED (junction no longer on the line)"])
                              continue
                          if any(math.hypot(v[0] - vx, v[1] - vy) <= vtol for part in parts for v in part):
                              continue
                          insert_vertex(parts, n[3], n[4], vx, vy, n[1], n[2])
                          done["vertices"] += 1
                          changed = True
                          log_rows.append(["ADD_VERTEX", fc, oid, "DONE"])
                      if oid in sp and len(parts) == 1:
                          cuts = []
                          total = parts_length(parts)
                          for (sx, sy) in sp[oid]:
                              n = nearest_on_parts(parts, sx, sy)
                              if (n is not None and n[0] <= max(tol, 0.001) * 2
                                      and n[5] > max(tol, 0.001) and n[5] < total - max(tol, 0.001)):
                                  cuts.append((n[4], n[1], n[2], n[5]))
                          if cuts:
                              pieces = split_part(parts[0], cuts)
                              if any(len(pc) < 2 for pc in pieces):
                                  ctx.warn("%s OBJECTID %s: split would create an empty piece - not split." % (fc, oid))
                                  pieces = [parts[0]]
                              parts = [pieces[0]]
                              for extra in pieces[1:]:
                                  pending.append([build_polyline([extra], sr, hz, hm)] + list(rr[2:]))
                              done["splits"] += len(pieces) - 1
                              changed = True
                              log_rows.append(["SPLIT_EDGE", fc, oid, "DONE into %d parts" % len(pieces)])
                      if changed:
                          rr[1] = build_polyline(parts, sr, hz, hm)
                          cur.updateRow(rr)
              finally:
                  del cur
            if pending:
                ic = arcpy.da.InsertCursor(path, ["SHAPE@"] + attr)
                try:
                    for vals in pending:
                        ic.insertRow(vals)
                finally:
                    del ic
        if done["skipped"] > max(10, int(0.2 * len(todo))):
            skipped_rows = [r for r in log_rows if "SKIPPED" in r[3]]
            write_csv(os.path.join(folder, "AutoFix_Skipped_%s.csv" % tag),
                      ["ACTION", "FEATURE_CLASS", "OBJECTID", "RESULT"], skipped_rows)
            ctx.flush()
            raise RuntimeError(
                "%d of %d approved actions no longer match the data (the plan is out of date, or it was already "
                "applied). NOTHING WAS SAVED. Run PREVIEW again and APPLY straight away. Details: "
                "AutoFix_Skipped_%s.csv" % (done["skipped"], len(todo), tag))
        edit.stopOperation()
        ok = True
    finally:
        edit.stopEditing(ok)
    write_csv(os.path.join(folder, "AutoFix_AppliedLog_%s.csv" % tag),
              ["ACTION", "FEATURE_CLASS", "OBJECTID", "RESULT"], log_rows)
    if done["skipped"]:
        write_csv(os.path.join(folder, "AutoFix_Skipped_%s.csv" % tag),
                  ["ACTION", "FEATURE_CLASS", "OBJECTID", "RESULT"], [r for r in log_rows if "SKIPPED" in r[3]])
    ctx.flush()
    ctx.info("Applied: %(deleted)d duplicates deleted, %(points)d points moved, %(ends)d edge ends moved, "
             "%(splits)d new lateral pieces created, %(vertices)d vertices added on mains, "
             "%(skipped)d skipped." % done)
    ctx.info("Applied log: AutoFix_AppliedLog_%s.csv (in the output folder)." % tag)


# ----------------------------------------------------------------------------
# Toolbox
# ----------------------------------------------------------------------------
class Toolbox(object):
    def __init__(self):
        self.label = "Water Networking Manager"
        self.alias = "DMAASNAB2GN"
        self.tools = [CreateGeodatabaseStructure, CreateFeatureClasses, CreateGeometricNetworkTool,
                      ConfigureConnectivityRules, AuditNetworkStructure, FindDisconnectedFeatures,
                      VerifyRepairNetwork, RebuildGeometricNetwork, ExportNetworkQCReport,
                      LoadSourceLayers, RunFullSetup, AutoFixNetwork]


class _Base(object):
    canRunInBackground = False

    def isLicensed(self):
        return True

    def updateParameters(self, parameters):
        d = dict((p.name, p) for p in parameters)
        pr = d.get("profile")
        if pr is not None and pr.altered and pr.value:
            prof = PROFILES.get(pr.valueAsText)
            if prof is not None and "network" in d and not d["network"].altered:
                d["network"].value = prof["network"]
            if prof is not None and "dataset" in d and not d["dataset"].altered:
                d["dataset"].value = prof["dataset"] or None

    def updateMessages(self, parameters):
        validate_common(parameters)


# 1 -------------------------------------------------------------------------
class CreateGeodatabaseStructure(_Base):
    def __init__(self):
        self.label = "1 Create Geodatabase Structure"
        self.description = "Creates (or validates) the NEW feature dataset. Never overwrites."

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds = get_ds(parameters, gdb, ctx)
            guard_names(ds)
            ensure_dataset(gdb, ds, ctx)
        run_tool(messages, parameters, "T1_Dataset", go)


# 2 -------------------------------------------------------------------------
class CreateFeatureClasses(_Base):
    def __init__(self):
        self.label = "2 Create Water Network Feature Classes"
        self.description = "Creates the nine empty DMA_* classes, fields and lateral subtypes."

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds = get_ds(parameters, gdb, ctx)
            guard_names(ds)
            ensure_dataset(gdb, ds, ctx)
            ensure_feature_classes(gdb, ds, ctx)
        run_tool(messages, parameters, "T2_FeatureClasses", go)


# 3 -------------------------------------------------------------------------
class CreateGeometricNetworkTool(_Base):
    def __init__(self):
        self.label = "3 Create Geometric Network"
        self.description = "Creates the new geometric network (no snapping). Skips if it exists."

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN, P_Z, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            guard_names(ds, gn)
            ensure_network(gdb, ds, gn, ctx, val(parameters, "ztol"))
        run_tool(messages, parameters, "T3_Network", go)


# 4 -------------------------------------------------------------------------
class ConfigureConnectivityRules(_Base):
    def __init__(self):
        self.label = "4 Configure Connectivity Rules (worksheet + checks)"
        self.description = ("ArcGIS Desktop 10.8 has no ArcPy tool to edit connectivity rules. "
                            "This tool checks prerequisites and writes the exact rule worksheet.")

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            guard_names(ds, gn)
            fd = os.path.join(gdb, ds)
            if not find_network(fd, gn):
                raise RuntimeError("Network %s not found. Run tool 3 first." % gn)
            if SUBTYPES:
                st = arcpy.da.ListSubtypes(os.path.join(fd, LATERALS))
                for code in sorted(SUBTYPES):
                    if code not in st or st[code]["Name"] != SUBTYPES[code]:
                        raise RuntimeError("Subtype %d (%s) missing on %s - run tool 2." % (code, SUBTYPES[code], LATERALS))
            ctx.info("Prerequisites OK: network exists (and lateral subtypes, where used).")
            ctx.info("Proposed edge-junction rules:")
            for edge, code, label, allowed in RULES:
                ctx.info("  %s [%s]: %s" % (edge, label, ", ".join(allowed)))
            ctx.warn("Rules must be entered manually (Geometric Network Properties > Connectivity). "
                     "Worksheet written - NOT configured by this tool.")
            write_rules_worksheet(folder, gn, ctx)
        run_tool(messages, parameters, "T4_Rules", go)


# 5 -------------------------------------------------------------------------
class AuditNetworkStructure(_Base):
    def __init__(self):
        self.label = "5 Audit Network Structure"
        self.description = "Read-only audit of classes, geometry types, SR, fields, subtypes, network and Enabled."

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            rows = audit_structure(gdb, ds, gn, ctx)
            for r in rows:
                if r[4] in ("FAIL", "WARN", "REVIEW"):
                    (ctx.warn if r[4] != "REVIEW" else ctx.info)("%s | %s | expected %s | actual %s | %s" % tuple(r))
            fails = sum(1 for r in rows if r[4] == "FAIL")
            ctx.info("Audit: %d checks, %d FAIL." % (len(rows), fails))
            path = os.path.join(folder, "Audit_%s_%s.csv" % (gn, now_tag()))
            write_csv(path, ["SECTION", "ITEM", "EXPECTED", "ACTUAL", "STATUS"], rows)
            ctx.info("Audit CSV: " + path)
        run_tool(messages, parameters, "T5_Audit", go)


# 6 -------------------------------------------------------------------------
class FindDisconnectedFeatures(_Base):
    def __init__(self):
        self.label = "6 Find Disconnected Features"
        self.description = "Read-only. Finds disconnected junctions and unconnected/dangling edges; exports CSV."

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_TOL, {"label": "Search distance for proposed fixes", "name": "search",
                                               "type": "GPDouble", "default": 1.0}, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds = get_ds(parameters, gdb, ctx)
            findings, stats = analyze(gdb, ds, val(parameters, "tol"), ctx, val(parameters, "search"))
            sub = [f for f in findings if f["CHECK"] in DISCONNECT_CHECKS]
            summarize(sub, ctx)
            path = os.path.join(folder, "Disconnected_%s_%s.csv" % (ds, now_tag()))
            write_csv(path, FINDING_HEADER, finding_rows(sub))
            ctx.info("Exported %d findings: %s" % (len(sub), path))
        run_tool(messages, parameters, "T6_Disconnected", go)


# 7 -------------------------------------------------------------------------
class VerifyRepairNetwork(_Base):
    def __init__(self):
        self.label = "7 Verify and Repair Network"
        self.description = ("REPORT_ONLY: full verification + proposed fixes (nothing changed). "
                            "APPLY_APPROVED: moves ONLY junction points whose row you set APPROVED=YES.")

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_TOL,
                        {"label": "Search distance for proposed fixes", "name": "search",
                         "type": "GPDouble", "default": 1.0},
                        {"label": "Mode", "name": "mode", "type": "GPString",
                         "default": "REPORT_ONLY", "filter": ["REPORT_ONLY", "APPLY_APPROVED"]},
                        {"label": "Approved repairs CSV (APPLY_APPROVED only)", "name": "approved",
                         "type": "DEFile", "ptype": "Optional"},
                        {"label": "I have a backup of the geodatabase (APPLY_APPROVED only)",
                         "name": "backup_ok", "type": "GPBoolean", "ptype": "Optional", "default": False},
                        P_OUT])
        prep_gdb_param(p)
        return p

    def updateMessages(self, parameters):
        validate_common(parameters)
        d = dict((p.name, p) for p in parameters)
        if d["mode"].value == "APPLY_APPROVED":
            if not d["approved"].value:
                d["approved"].setErrorMessage("Provide the approved repairs CSV.")
            if not d["backup_ok"].value:
                d["backup_ok"].setErrorMessage("Tick this only after you have made a backup.")

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds = get_ds(parameters, gdb, ctx)
            tol, search = val(parameters, "tol"), val(parameters, "search")
            mode = val(parameters, "mode")
            if mode == "REPORT_ONLY":
                findings, stats = analyze(gdb, ds, tol, ctx, search)
                summarize(findings, ctx)
                tag = now_tag()
                p1 = os.path.join(folder, "Verify_%s_%s.csv" % (ds, tag))
                write_csv(p1, FINDING_HEADER, finding_rows(findings))
                fixes = [f for f in findings if f["PROPOSED_ACTION"]]
                p2 = os.path.join(folder, "Proposed_Repairs_%s_%s.csv" % (ds, tag))
                write_csv(p2, ["FEATURE_CLASS", "OBJECTID", "ACTION", "NEW_X", "NEW_Y", "DETAIL", "APPROVED"],
                          [[f["FEATURE_CLASS"], f["OBJECTID"], f["PROPOSED_ACTION"], f["NEW_X"], f["NEW_Y"],
                            f["DETAIL"], ""] for f in fixes])
                ctx.info("Verification report: " + p1)
                ctx.info("Proposed repairs (%d): %s" % (len(fixes), p2))
                ctx.warn("NOTHING was changed. To approve a repair put YES in the APPROVED column of "
                         "the proposals CSV, then run this tool with APPLY_APPROVED.")
                return
            # APPLY_APPROVED
            if not val(parameters, "backup_ok"):
                raise RuntimeError("Backup confirmation not ticked.")
            rows = [r for r in read_csv_dicts(val(parameters, "approved"))
                    if r.get("APPROVED", "").upper() == "YES" and r.get("ACTION", "").upper() == "MOVE_POINT"]
            ctx.info("%d approved MOVE_POINT rows." % len(rows))
            if not rows:
                return
            fd = os.path.join(gdb, ds)
            edit = arcpy.da.Editor(gdb)
            edit.startEditing(False, False)
            edit.startOperation()
            moved = 0
            try:
                for r in rows:
                    fc = r["FEATURE_CLASS"]
                    if fc not in JUNCTIONS:
                        ctx.warn("Row skipped (only junction classes may be moved): %s" % fc)
                        continue
                    path = os.path.join(fd, fc)
                    oidf = arcpy.Describe(path).OIDFieldName
                    where = "%s = %d" % (oidf, int(r["OBJECTID"]))
                    cur = arcpy.da.UpdateCursor(path, ["SHAPE@XY"], where)
                    try:
                        for row in cur:
                            row[0] = (float(r["NEW_X"]), float(r["NEW_Y"]))
                            cur.updateRow(row)
                            moved += 1
                    finally:
                        del cur
                edit.stopOperation()
                edit.stopEditing(True)
            except Exception:
                edit.stopOperation()
                edit.stopEditing(False)
                raise
            ctx.info("Moved %d junction(s). Re-run REPORT_ONLY to confirm." % moved)
        run_tool(messages, parameters, "T7_Verify", go)


# 8 -------------------------------------------------------------------------
class RebuildGeometricNetwork(_Base):
    def __init__(self):
        self.label = "8 Rebuild Geometric Network (delete + recreate NEW network only)"
        self.description = ("Deletes and re-creates ONLY the new network, preserving Enabled values. "
                            "Connectivity rules are lost and must be re-entered (tool 4 worksheet).")

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN,
                        {"label": "Make a full geodatabase backup first", "name": "do_backup",
                         "type": "GPBoolean", "default": True},
                        {"label": "I understand connectivity rules will be removed and must be re-entered",
                         "name": "confirm", "type": "GPBoolean", "default": False},
                        P_Z, P_OUT])
        prep_gdb_param(p)
        return p

    def updateMessages(self, parameters):
        validate_common(parameters)
        d = dict((p.name, p) for p in parameters)
        if not d["confirm"].value:
            d["confirm"].setErrorMessage("Tick to confirm.")

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            guard_names(ds, gn)
            fd = os.path.join(gdb, ds)
            path = find_network(fd, gn)
            if not path:
                raise RuntimeError("Network %s not found in %s." % (gn, ds))
            members = [n.lower() for n in arcpy.Describe(path).featureClassNames]
            if sorted(members) != sorted(n.lower() for n in ALL_NAMES):
                raise RuntimeError("Network members differ from the nine DMA_* classes - refusing to rebuild.")
            if val(parameters, "do_backup"):
                make_backup(gdb, ctx)
            ctx.warn("Deleting network %s (feature classes and features are kept)." % gn)
            arcpy.Delete_management(path)
            ctx.info("Re-creating %s." % gn)
            build_network(fd, gn, val(parameters, "ztol"), ctx)
            if not find_network(fd, gn):
                raise RuntimeError("Re-creation failed - restore from the backup.")
            ctx.warn("Rebuilt. Re-enter connectivity rules now (see tool 4 worksheet).")
            write_rules_worksheet(folder, gn, ctx)
        run_tool(messages, parameters, "T8_Rebuild", go)


# 9 -------------------------------------------------------------------------
class ExportNetworkQCReport(_Base):
    def __init__(self):
        self.label = "9 Export Network QC Report"
        self.description = "Read-only. Writes Excel-compatible CSV summary + findings."

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN, P_TOL,
                        {"label": "Search distance for proposed fixes", "name": "search",
                         "type": "GPDouble", "default": 1.0}, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            audit = audit_structure(gdb, ds, gn, ctx)
            findings, stats = analyze(gdb, ds, val(parameters, "tol"), ctx, val(parameters, "search"))
            summarize(findings, ctx)
            write_reports(folder, "QC_%s_%s" % (gn, now_tag()), audit, findings, stats, ctx)
        run_tool(messages, parameters, "T9_QC", go)


# 10 ------------------------------------------------------------------------
class LoadSourceLayers(_Base):
    def __init__(self):
        self.label = "10 Load Source Layers into Network Classes"
        self.description = ("Appends your existing layers (e.g. Mains, Laterals, Hydrants...) into the matching "
                            "NEW DMA_* classes. DRY RUN by default. Sources are only read, never edited.")

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN])
        vt = arcpy.Parameter(displayName="Source layers -> target class (blank target = match by layer name)",
                             name="mapping", datatype="GPValueTable", parameterType="Required", direction="Input")
        vt.columns = [["GPFeatureLayer", "Source layer"], ["GPString", "Target class"]]
        vt.filters[1].type = "ValueList"
        vt.filters[1].list = ALL_NAMES
        p.append(vt)
        p += new_params([
            {"label": "Subtype for loaded laterals", "name": "lat_sub", "type": "GPString",
             "default": "Leave blank", "filter": ["Leave blank", "SERVICE_LATERAL", "HYDRANT_LATERAL"]},
            {"label": "DRY RUN only (report, load nothing)", "name": "dry", "type": "GPBoolean", "default": True},
            {"label": "I have a backup of the geodatabase (needed to load)", "name": "backup_ok",
             "type": "GPBoolean", "ptype": "Optional", "default": False},
            P_OUT])
        prep_gdb_param(p)
        return p

    def updateMessages(self, parameters):
        validate_common(parameters)
        d = dict((p.name, p) for p in parameters)
        if d["dry"].value is False and not d["backup_ok"].value:
            d["backup_ok"].setErrorMessage("Tick only after making a backup, or keep DRY RUN ticked.")

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            guard_names(ds, gn)
            fd = os.path.join(gdb, ds)
            if not MANAGED:
                raise RuntimeError("Tool 10 is for the DMA_9 profile (loading INTO new empty classes). "
                                   "The NAMA_11 profile already holds your data.")
            dry = bool(val(parameters, "dry", True))
            lat_sub = val(parameters, "lat_sub", "Leave blank")
            mapping = [p for p in parameters if p.name == "mapping"][0].values or []
            report = []
            todo = []
            for row in mapping:
                src = row[0]
                tgt = row[1] if len(row) > 1 and row[1] else None
                try:
                    d = arcpy.Describe(src)
                    sname = d.name
                except Exception:
                    report.append([str(src), "", "", "", "SKIPPED", "cannot be read"])
                    continue
                if not tgt:
                    tgt = DEFAULT_SOURCE_MAP.get(sname.lower())
                if not tgt:
                    ctx.warn("%s: no target class (no default match) - skipped." % sname)
                    report.append([sname, "", "", "", "UNMAPPED", "choose a target class or leave out"])
                    continue
                tpath = os.path.join(fd, tgt)
                if not arcpy.Exists(tpath):
                    report.append([sname, tgt, "", "", "SKIPPED", "target missing - run tools 2/3"])
                    continue
                cat = getattr(d, "catalogPath", "") or ""
                if os.path.normcase(cat).startswith(os.path.normcase(fd + os.sep)):
                    report.append([sname, tgt, "", "", "SKIPPED", "source is inside the NEW dataset"])
                    continue
                shape = [s[3] for s in FC_SPEC if s[0] == tgt][0]
                if d.shapeType != shape:
                    report.append([sname, tgt, "", "", "SKIPPED", "geometry %s vs %s" % (d.shapeType, shape)])
                    continue
                sr = d.spatialReference
                if sr.factoryCode != SR_EPSG:
                    report.append([sname, tgt, "", "", "SKIPPED",
                                   "coordinate system %s - project to EPSG:%d first" % (sr.name, SR_EPSG)])
                    continue
                n = get_count(src)
                sf = set(f.name.upper() for f in arcpy.ListFields(src))
                tf = set(f.name.upper() for f in arcpy.ListFields(tpath))
                common = sorted(x for x in (sf & tf) if x not in ("OBJECTID", "SHAPE", "ENABLED", "FID")
                                and not x.startswith("SHAPE"))
                lost = sorted(x for x in (sf - tf) if x not in ("OBJECTID", "SHAPE", "FID")
                              and not x.startswith("SHAPE"))
                report.append([sname, tgt, n, ", ".join(common), "OK" if dry else "WILL LOAD",
                               "source fields NOT copied: " + ", ".join(lost)])
                ctx.info("%s -> %s: %d features, %d matching fields, %d source fields not copied."
                         % (sname, tgt, n, len(common), len(lost)))
                todo.append((src, tpath, tgt))
            path = os.path.join(folder, "LoadPlan_%s.csv" % now_tag())
            write_csv(path, ["SOURCE", "TARGET", "FEATURES", "MATCHING_FIELDS", "STATUS", "NOTE"], report)
            ctx.info("Load plan: " + path)
            if dry:
                ctx.warn("DRY RUN - nothing loaded. Untick DRY RUN (and tick backup) to load.")
                return
            make_backup(gdb, ctx)
            for src, tpath, tgt in todo:
                ctx.info("Appending %s -> %s" % (src, tgt))
                arcpy.Append_management(src, tpath, "NO_TEST")
                ctx.info("  %s now has %d features." % (tgt, get_count(tpath)))
                if tgt == LATERALS and lat_sub != "Leave blank":
                    code = [c for c in SUBTYPES if SUBTYPES[c] == lat_sub][0]
                    edit = arcpy.da.Editor(gdb)
                    edit.startEditing(False, False)
                    edit.startOperation()
                    try:
                        cur = arcpy.da.UpdateCursor(tpath, [SUBTYPE_FIELD], "%s IS NULL" % SUBTYPE_FIELD)
                        try:
                            for r in cur:
                                r[0] = code
                                cur.updateRow(r)
                        finally:
                            del cur
                        edit.stopOperation()
                        edit.stopEditing(True)
                    except Exception:
                        edit.stopOperation()
                        edit.stopEditing(False)
                        raise
                    ctx.info("  LATERAL_CODE set to %d where it was empty." % code)
            ctx.info("Load complete. Run tool 5 and 6 / 9 next. Selections on source layers were honoured.")
        run_tool(messages, parameters, "T10_Load", go)


# 11 ------------------------------------------------------------------------
class RunFullSetup(_Base):
    def __init__(self):
        self.label = "11 Run Full Setup (one click: backup, create, audit, QC)"
        self.description = ("Select the .gdb and run: backup > dataset > feature classes > network > "
                            "rule worksheet > audit > QC reports. Safe to re-run; existing items are kept.")

    def getParameterInfo(self):
        p = new_params([P_GDB, P_PROFILE, P_DS, P_GN, P_TOL,
                        {"label": "Search distance for proposed fixes", "name": "search",
                         "type": "GPDouble", "default": 1.0},
                        {"label": "Make a full geodatabase backup first", "name": "do_backup",
                         "type": "GPBoolean", "default": True}, P_Z, P_OUT])
        prep_gdb_param(p)
        return p

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds, gn = get_ds(parameters, gdb, ctx), get_gn(parameters)
            guard_names(ds, gn)
            if val(parameters, "do_backup"):
                make_backup(gdb, ctx)
            ensure_dataset(gdb, ds, ctx)
            ensure_feature_classes(gdb, ds, ctx)
            ensure_network(gdb, ds, gn, ctx, val(parameters, "ztol"))
            write_rules_worksheet(folder, gn, ctx)
            audit = audit_structure(gdb, ds, gn, ctx)
            findings, stats = analyze(gdb, ds, val(parameters, "tol"), ctx, val(parameters, "search"))
            summarize(findings, ctx)
            write_reports(folder, "QC_%s_%s" % (gn, now_tag()), audit, findings, stats, ctx)
            ctx.warn("Next (manual): enter connectivity rules from the worksheet, then load data with tool 10.")
        run_tool(messages, parameters, "T11_FullSetup", go)


# 12 ------------------------------------------------------------------------
class AutoFixNetwork(_Base):
    def __init__(self):
        self.label = "12 Auto-Fix Network Errors (preview, then apply)"
        self.description = (
            "Fixes the common errors from tool 7 in bulk: snaps stray tapping points onto their main (with "
            "their lateral end), snaps dangling edge ends to the nearest junction/end, splits laterals at "
            "junctions lying on them, removes duplicate junctions. PREVIEW writes a plan CSV and changes "
            "nothing. APPLY makes a backup, then applies the plan (rows marked APPROVED = NO are skipped).")

    def getParameterInfo(self):
        def b(label, name, default=True):
            return {"label": label, "name": name, "type": "GPBoolean", "ptype": "Optional", "default": default}
        p = new_params([
            P_GDB, P_PROFILE, P_DS, P_TOL,
            {"label": "Mode", "name": "mode", "type": "GPString", "default": "PREVIEW",
             "filter": ["PREVIEW", "APPLY"]},
            {"label": "Maximum distance to move a tapping point onto its main", "name": "snap_tap",
             "type": "GPDouble", "default": 1.0},
            {"label": "Maximum distance to snap a dangling edge end", "name": "snap_end",
             "type": "GPDouble", "default": 1.0},
            b("Fix: tapping points slightly off their main (and move their lateral end with them)", "fix_taps"),
            b("Fix: dangling edge ends (snap to nearest junction / edge end)", "fix_ends"),
            b("Fix: split laterals where a junction lies on them", "fix_splits"),
            b("Fix: delete duplicate junctions (attributes saved to CSV first)", "fix_dups"),
            b("Fix: add a vertex on mains where a junction sits between vertices (needed to connect)", "fix_vertices"),
            b("Rule: washout valve on a washout drainage lateral - snap the valve onto the lateral AND split the lateral at the valve", "rule_washout"),
            {"label": "Plan CSV to apply (APPLY only; blank = build a fresh plan now)", "name": "plan",
             "type": "DEFile", "ptype": "Optional"},
            b("APPLY: make an automatic full geodatabase backup first", "do_backup"),
            b("APPLY: I reviewed the plan and approve these automatic edits", "approve", False),
            P_OUT])
        prep_gdb_param(p)
        return p

    def updateMessages(self, parameters):
        validate_common(parameters)
        d = dict((p.name, p) for p in parameters)
        for k in ("snap_tap", "snap_end"):
            if d[k].value is not None and d[k].value <= 0:
                d[k].setErrorMessage("Must be greater than zero.")
        if d["mode"].value == "APPLY" and not d["approve"].value:
            d["approve"].setErrorMessage("Tick this to confirm you reviewed the plan (run PREVIEW first).")

    def execute(self, parameters, messages):
        def go(ctx, gdb, folder):
            ds = get_ds(parameters, gdb, ctx)
            tol = val(parameters, "tol")
            mode = val(parameters, "mode")
            tag = now_tag()
            if tol > 0.002:
                ctx.warn("Tolerance %s is larger than a typical network XY tolerance (0.001). Gaps up to %s would be "
                         "treated as connected here but will NOT connect in the geometric network. Use 0.001." % (tol, tol))
            plan_rows = None
            if mode == "APPLY" and val(parameters, "plan"):
                plan_rows = read_csv_dicts(val(parameters, "plan"))
                ctx.info("Using plan CSV: %s (%d rows)" % (val(parameters, "plan"), len(plan_rows)))
            else:
                opts = {"taps": val(parameters, "fix_taps"), "ends": val(parameters, "fix_ends"),
                        "splits": val(parameters, "fix_splits"), "dups": val(parameters, "fix_dups"),
                        "vertices": val(parameters, "fix_vertices"), "washout": val(parameters, "rule_washout")}
                inp = load_fix_inputs(os.path.join(gdb, ds), ctx)
                rows, stats = plan_fixes(inp, tol, val(parameters, "snap_tap"), val(parameters, "snap_end"), opts, ctx.info)
                report_plan(rows, stats, ctx)
                path = os.path.join(folder, "AutoFix_Plan_%s_%s.csv" % (ds, tag))
                write_csv(path, PLAN_HEADER, rows)
                ctx.info("Plan written: " + path)
                plan_rows = [dict(zip(PLAN_HEADER, [_s(v) for v in r])) for r in rows]
                if mode == "PREVIEW":
                    ctx.warn("PREVIEW only - NOTHING was changed. Open the plan CSV, put NO in APPROVED for any "
                             "row you do not want, then run again with mode APPLY and that CSV.")
                    return
            if val(parameters, "do_backup"):
                make_backup(gdb, ctx)
            else:
                ctx.warn("Automatic backup was switched off - make sure you have your own backup.")
            apply_fix_plan(gdb, ds, plan_rows, tol, folder, tag, ctx)
            ctx.warn("Now re-run tool 7 (REPORT_ONLY) to confirm what is left. Remaining REVIEW items need a person.")
        run_tool(messages, parameters, "T12_AutoFix", go)
