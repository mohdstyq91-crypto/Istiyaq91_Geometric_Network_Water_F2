# -*- coding: utf-8 -*-
"""
locate_build_errors.py  -  READ-ONLY. For each feature listed in the network build errors table (error 16 = junction not
connected to any edge) it prints the class, X/Y, the nearest main/lateral, how far away it is, and whether the line has
a VERTEX at that spot. That tells you which manual fix applies. Nothing is edited.

Run (ArcMap closed):  C:\\Python27\\ArcGIS10.8\\python.exe locate_build_errors.py
"""
import arcpy, os, csv, math

GDB = r"C:\OXY GIS\RAMESH GIS\20-12-2026\PROCESS\AL AWABI-AWA-04-16.04.2026.gdb"
DS = "NAMA_Water"
BUILD_CSV = r"C:\PATH\TO\NAMA_Water_Net_BUILDER_1.csv"
# ClassID -> class name. These were inferred from earlier runs (87 = Control_Valves, 21 = Fittings). The script
# checks that the ObjectID really exists in that class and says so if not.
CLASS_BY_ID = {"87": "Control_Valves", "21": "Fittings"}
JUNCTIONS = ["Fittings", "Flow_Meters", "Hydrants", "Control_Valves", "Air_Valve", "Meter",
             "Pressure_Point", "Sampling_Point", "Lateral_Points"]
EDGES = ["Mains", "Laterals"]
TOL = 0.001


def closest(x, y, lines):
    """-> (distance, line name, oid, distance to the nearest VERTEX of that line) for the nearest line."""
    best = None
    for name, oid, pts in lines:
        dv = min(math.hypot(x - px, y - py) for px, py in pts)
        for i in range(len(pts) - 1):
            (x1, y1), (x2, y2) = pts[i], pts[i + 1]
            dx, dy = x2 - x1, y2 - y1
            l2 = dx * dx + dy * dy
            t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / l2))
            d = math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))
            if best is None or d < best[0]:
                best = (d, name, oid, dv)
    return best


def advice(c):
    d, name, oid, dv = c
    if d > 0.5:
        return "NOT NEAR ANY LINE (%.2f m): a real gap. Extend the line to it, or move the point onto a line." % d
    if d > TOL:
        return "%.1f cm off the line: move the point onto the line, or snap the line end to it." % (d * 100)
    if dv > TOL:
        return "ON the line but the line has NO VERTEX here (nearest vertex %.2f m): insert a vertex at the point." % dv
    if name == "Laterals":
        return "At a lateral vertex: if it is mid-lateral, the lateral must be split here (simple edge)."
    return "Sits at a vertex: connectivity should exist - run Verify Network Connectivity."


def main():
    fd = os.path.join(GDB, DS)
    lines = []
    for n in EDGES:
        cur = arcpy.da.SearchCursor(os.path.join(fd, n), ["OID@", "SHAPE@"])
        try:
            for oid, g in cur:
                if g is not None:
                    for part in g:
                        lines.append((n, oid, [(p.X, p.Y) for p in part if p is not None]))
        finally:
            del cur
    f = open(BUILD_CSV, "rb")
    try:
        errs = list(csv.DictReader(f))
    finally:
        f.close()
    print("%d build error(s)\n" % len(errs))
    for e in errs:
        cls, oid = CLASS_BY_ID.get(e["ClassID"]), int(e["ObjectID"])
        found = None
        for n in ([cls] if cls else []) + JUNCTIONS:
            cur = arcpy.da.SearchCursor(os.path.join(fd, n), ["OID@", "SHAPE@XY"], "OBJECTID = %d" % oid)
            try:
                for r in cur:
                    found = (n, r[1])
            finally:
                del cur
            if found:
                break
        if not found:
            print("ClassID %s OBJECTID %d: not found in the junction classes." % (e["ClassID"], oid))
            continue
        n, xy = found
        note = "" if n == cls else "   (NOTE: not in %s - class guess was wrong)" % cls
        c = closest(xy[0], xy[1], lines)
        print("%s OBJECTID %d   X=%.3f Y=%.3f%s" % (n, oid, xy[0], xy[1], note))
        print("    nearest line: %s %s, %.4f m away" % (c[1], c[2], c[0]))
        print("    -> " + advice(c) + "\n")


if __name__ == "__main__":
    main()
