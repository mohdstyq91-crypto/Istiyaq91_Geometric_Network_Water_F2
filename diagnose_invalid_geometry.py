# -*- coding: utf-8 -*-
"""
diagnose_invalid_geometry.py  -  READ-ONLY. Explains why network features were reported as
"N network features have invalid geometry. Expecting object to be local" (build error type 16).

It (1) maps the ClassID numbers in NAMA_Water_Net_BUILDER.csv to your class names, (2) shows each class's Z/M
settings and the dataset Z/M domains, and (3) for every junction compares the elevation (Z) of the point with the
elevation of the main/lateral it sits on, for features the build rejected and for features it accepted.

Run with ArcMap closed:   C:\\Python27\\ArcGIS10.8\\python.exe diagnose_invalid_geometry.py
Nothing is edited.
"""
import arcpy, os, csv, math, collections

GDB = r"C:\OXY GIS\RAMESH GIS\20-12-2026\PROCESS\AL AWABI-AWA-04-16.04.2026.gdb"
DS = "NAMA_Water"
BUILD_CSV = r"C:\OXY GIS\RAMESH GIS\20-12-2026\PROCESS\OUTPUT\NAMA_Water_Net_BUILDER.csv"
TOL = 0.001
JUNCTIONS = ["Fittings", "Flow_Meters", "Hydrants", "Control_Valves", "Air_Valve", "Meter",
             "Pressure_Point", "Sampling_Point", "Lateral_Points"]
EDGES = ["Mains", "Laterals"]


def isnum(v):
    return v is not None and v == v


def nearest(x, y, lines, tol):
    """lines: [(name, oid, [(x, y, z), ...])] -> (distance, name, oid, z_on_line) of the closest line within tol."""
    best = None
    for name, oid, pts in lines:
        for i in range(len(pts) - 1):
            (x1, y1, z1), (x2, y2, z2) = pts[i], pts[i + 1]
            dx, dy = x2 - x1, y2 - y1
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / l2))
            d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
            if d <= tol and (best is None or d < best[0]):
                z = z1 + t * (z2 - z1) if isnum(z1) and isnum(z2) else None
                best = (d, name, oid, z)
    return best


def main():
    fd = os.path.join(GDB, DS)
    sr = arcpy.Describe(fd).spatialReference
    print("Dataset spatial reference: %s" % sr.name)
    for a in ("ZDomain", "MDomain", "ZTolerance", "XYTolerance"):
        try:
            print("  %-12s %s" % (a, getattr(sr, a)))
        except Exception:
            pass
    errs = collections.defaultdict(set)
    f = open(BUILD_CSV, "rb")
    try:
        for r in csv.DictReader(f):
            errs[r["ClassID"]].add(int(r["ObjectID"]))
    finally:
        f.close()
    oids, info = {}, {}
    for n in JUNCTIONS + EDGES:
        p = os.path.join(fd, n)
        d = arcpy.Describe(p)
        info[n] = (d.hasZ, d.hasM)
        oids[n] = set(r[0] for r in arcpy.da.SearchCursor(p, ["OID@"]))
    print("\nCLASS        Z      M      features")
    for n in EDGES + JUNCTIONS:
        print("%-14s %-6s %-6s %d" % (n, info[n][0], info[n][1], len(oids[n])))
    print("\nBuild error groups -> best matching class (by ObjectID overlap):")
    guess = {}
    for cid in sorted(errs, key=lambda c: -len(errs[c])):
        s = errs[cid]
        top = sorted(((len(s & oids[n]) / float(len(s)), n) for n in oids), reverse=True)[:2]
        guess[cid] = top[0][1]
        print("  ClassID %-4s %3d errors -> %s (%.0f%%), next: %s (%.0f%%)" % (cid, len(s), top[0][1], top[0][0] * 100, top[1][1], top[1][0] * 100))
    bad = dict((guess[c], errs[c]) for c in errs)
    lines = []
    for n in EDGES:
        cur = arcpy.da.SearchCursor(os.path.join(fd, n), ["OID@", "SHAPE@"])
        try:
            for oid, g in cur:
                if g is None:
                    continue
                for part in g:
                    lines.append((n, oid, [(p.X, p.Y, p.Z) for p in part if p is not None]))
        finally:
            del cur
    print("\nJUNCTION CHECK (XY within %.4g of a line; dz = point Z minus line Z at that spot)" % TOL)
    print("%-15s %-9s %5s %6s %6s %7s %7s %9s" % ("class", "status", "n", "onLine", "noZ", "dz>.001", "dz>.05", "max|dz|"))
    for n in JUNCTIONS:
        stats = {"rejected": [0, 0, 0, 0, 0, 0.0], "accepted": [0, 0, 0, 0, 0, 0.0]}
        cur = arcpy.da.SearchCursor(os.path.join(fd, n), ["OID@", "SHAPE@"])
        try:
            for oid, g in cur:
                s = stats["rejected" if oid in bad.get(n, ()) else "accepted"]
                s[0] += 1
                if g is None:
                    continue
                p = g.firstPoint
                hit = nearest(p.X, p.Y, lines, TOL)
                if hit is None:
                    continue
                s[1] += 1
                if not isnum(p.Z) or hit[3] is None:
                    s[2] += 1
                    continue
                dz = abs(p.Z - hit[3])
                s[3] += dz > 0.001
                s[4] += dz > 0.05
                s[5] = max(s[5], dz)
        finally:
            del cur
        for k in ("rejected", "accepted"):
            s = stats[k]
            if s[0]:
                print("%-15s %-9s %5d %6d %6d %7d %7d %9.3f" % (n, k, s[0], s[1], s[2], s[3], s[4], s[5]))
    print("\nHOW TO READ: if the REJECTED rows show many 'dz>.001' the Z difference is the cause (rebuild with Z blank).")
    print("If 'noZ' is high the points have no usable elevation. If neither, send me this whole output.")


if __name__ == "__main__":
    main()
