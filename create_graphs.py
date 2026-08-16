#!/usr/bin/env python3
"""CDF graph (CSV + PNG + PDF) per track from results.db. Usage: ./create_graphs.py [-d results.db] [-t track5B-amc]"""

import argparse
import base64
import glob
import os
import re
import sqlite3
import subprocess
import sys

import check_wrong

BLUE = "\033[94m"
GREEN = "\033[92m"
RED = "\033[91m"
RESET = "\033[0m"

TMP_DIR = "tmp"
TIMEOUT = 3600.0
XMIN = 0.1
TIME_FLOOR = 0.01  # runsolver's resolution; keeps 0.00 times on a log axis
TAIL_START = 300.0
TAIL_TIC = 300.0
SKIP_TRACKS = set()
# (solver_type, solver_subtype) pairs left off the graphs
SKIP_SERIES = set()
VB_LABEL = "Virtual Best"
# answers carried as exact rationals rather than a floating format
EXACT_TYPES = {"arb frac", "arb int"}

PALETTE = [
    "#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4",
    "#008080", "#9a6324", "#800000", "#808000", "#000075",
    "#f032e6", "#46f0f0", "#bcf60c", "#fabebe", "#a9a9a9",
    "#ff8c00", "#2f4f4f", "#dda0dd",
]


def sanitize(name):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)


def gp_str(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def get_series(con, track):
    """One entry per (solver_type, subtype, config) in this track, with a label
    that is as short as possible while staying unique within the track."""
    rows = con.execute(
        "SELECT DISTINCT solver_type, solver_subtype, config FROM results "
        "WHERE track=? ORDER BY solver_type, solver_subtype, config",
        (track,),
    ).fetchall()
    rows = [r for r in rows if (r[0], r[1]) not in SKIP_SERIES]

    by_type = {}
    for r in rows:
        by_type.setdefault(r[0], []).append(r)

    series = []
    for group in by_type.values():
        names = [re.sub(r"\.sh$", "", r[1] or "?") for r in group]
        pre = len(os.path.commonprefix(names)) if len(set(names)) > 1 else 0
        for (solver_type, subtype, config), name in zip(group, names):
            label = solver_type
            if len(group) > 1:
                label += "/" + (name[pre:] or name)
            series.append([label, solver_type, subtype, config])

    seen = {}
    for s in series:
        seen[s[0]] = seen.get(s[0], 0) + 1
    for s in series:
        if seen[s[0]] > 1:
            s[0] += f"#{s[3]}"
    return series


def solved_times(con, track, solver_type, subtype, config):
    """Sorted solve times, one per instance."""
    rows = con.execute(
        "SELECT MIN(cpu_time) FROM results "
        "WHERE track=? AND solver_type=? AND solver_subtype IS ? AND config IS ? "
        "  AND solution IS NOT NULL AND cpu_time IS NOT NULL "
        "GROUP BY instance ORDER BY 1",
        (track, solver_type, subtype, config),
    ).fetchall()
    return [r[0] for r in rows]


def solution_kinds(con, track, solver_type, subtype, config):
    """Counts over reported solutions (one per solved instance)."""
    rows = con.execute(
        "SELECT exactness, solution_type, COUNT(*) FROM results "
        "WHERE track=? AND solver_type=? AND solver_subtype IS ? AND config IS ? "
        "  AND solution IS NOT NULL GROUP BY 1, 2",
        (track, solver_type, subtype, config),
    ).fetchall()
    k = {"exact": 0, "approx": 0, "float": 0, "rational": 0}
    for exactness, stype, n in rows:
        k[exactness] = k.get(exactness, 0) + n
        k["rational" if stype in EXACT_TYPES else "float"] += n
    return k


def attempted(con, track, solver_type, subtype, config):
    return con.execute(
        "SELECT COUNT(DISTINCT instance) FROM results "
        "WHERE track=? AND solver_type=? AND solver_subtype IS ? AND config IS ?",
        (track, solver_type, subtype, config),
    ).fetchone()[0]


def virtual_best(con, track, keys):
    """The entry for a meta-solver that runs all of `keys` in parallel: every
    instance any of them solved, at the earliest time any of them solved it."""
    keys = set(keys)
    best, insts = {}, set()
    rows = con.execute(
        "SELECT instance, solver_type, solver_subtype, config, cpu_time, "
        "       exactness, solution_type, solution "
        "FROM results WHERE track=?",
        (track,),
    ).fetchall()
    for inst, st, sub, cfg, t, exactness, stype, sol in rows:
        if (st, sub, cfg) not in keys:
            continue
        insts.add(inst)
        if sol is None or t is None:
            continue
        if inst not in best or t < best[inst][0]:
            best[inst] = (t, exactness, stype)

    kinds = {"exact": 0, "approx": 0, "float": 0, "rational": 0}
    for _, exactness, stype in best.values():
        kinds[exactness] = kinds.get(exactness, 0) + 1
        kinds["rational" if stype in EXACT_TYPES else "float"] += 1

    times = sorted(t for t, _, _ in best.values())
    return {
        "label": VB_LABEL,
        "times": times,
        "total": len(insts),
        "par2": sum(times) + (len(insts) - len(times)) * 2 * TIMEOUT,
        "wrong": 0,
        "check": "virtual",
        "kinds": kinds,
    }


def write_data(outdir, track, entries):
    """Per-series CDF files for gnuplot + one combined CSV for the track."""
    for stale in glob.glob(os.path.join(outdir, f"{track}-*.cdf")):
        os.unlink(stale)
    combined = os.path.join(outdir, f"{track}.csv")
    with open(combined, "w") as csv:
        csv.write("track,solver,num_solved,cpu_time\n")
        for e in entries:
            e["cdf_file"] = os.path.join(outdir, f"{track}-{sanitize(e['label'])}.cdf")
            with open(e["cdf_file"], "w") as f:
                for i, t in enumerate(e["times"]):
                    # runsolver rounds to 10ms, so sub-10ms runs report 0.00 and
                    # would fall off the log x-axis
                    f.write(f"{i + 1}\t{max(t, TIME_FLOOR)}\n")
                    csv.write(f"{track},{e['label']},{i + 1},{t}\n")
                # hold the curve flat to the timeout, else a solver whose last
                # solve predates the plot's xmin draws nothing at all
                if e["times"][-1] < TIMEOUT:
                    f.write(f"{len(e['times'])}\t{TIMEOUT}\n")
    return combined


def print_table(track, entries):
    w = max(len("solver"), max(len(e["label"]) for e in entries))
    print(f"\n{GREEN}{track}{RESET}")
    hdr = (f"  {'solver':<{w}} {'solved':>7} {'of':>5} {'PAR2':>12} {'median':>9}"
           f" {'exact':>6} {'approx':>7} {'float':>6} {'rational':>9}  check")
    print(hdr)
    print("  " + "-" * (len(hdr) - 2))
    for e in sorted(entries, key=lambda x: (x["wrong"], -len(x["times"]), x["par2"])):
        med = e["times"][len(e["times"]) // 2]
        flag = f"{RED}WRONG ({e['wrong']}){RESET}" if e["wrong"] else e["check"]
        k = e["kinds"]
        print(f"  {e['label']:<{w}} {len(e['times']):>7} {e['total']:>5} "
              f"{e['par2']:>12.1f} {med:>9.2f} {k['exact']:>6} {k['approx']:>7} "
              f"{k['float']:>6} {k['rational']:>9}  {flag}")
    if any(e["wrong"] for e in entries):
        print(f"  {RED}WRONG solvers are excluded from the graphs "
              f"(see check_wrong.py for the miscounts){RESET}")


VARIANTS = [
    ("", True, XMIN, "0:", "full range, log time", None),
    ("-tail", False, TAIL_START, "*:*", f"from {TAIL_START:.0f}s, linear time",
     f"{TAIL_START:.0f}, {TAIL_TIC:.0f}, {TIMEOUT:.0f}"),
]


def gen_gnuplot(outdir, track, entries, suffix, logx, xmin, yrange, desc, xtics):
    gp_file = os.path.join(outdir, f"cdf-{track}{suffix}.gnuplot")
    pdf_file = os.path.join(outdir, f"cdf-{track}{suffix}.pdf")
    png_file = os.path.join(outdir, f"cdf-{track}{suffix}.png")

    plot = []
    i = 0
    for e in sorted(entries, key=lambda x: -len(x["times"])):
        title = f"{e['label']} ({len(e['times'])})"
        if e["label"] == VB_LABEL:
            style = 'lc rgb "#000000" lw 2 pt 6 ps 0.5'
        else:
            style = (f'lc rgb "{PALETTE[i % len(PALETTE)]}" lw 2 '
                     f'pt {(i % 12) + 1} ps 0.5')
            i += 1
        plot.append(f'"{gp_str(e["cdf_file"])}" u 2:1 with linespoints '
                    f'{style} title "{gp_str(title)}"')

    with open(gp_file, "w") as f:
        for term, out, keyfont in [
            ('pdfcairo size 45cm,32cm background "#d0d0d0"', pdf_file, ",22"),
            ('pngcairo size 1000,750 background "#d0d0d0"', png_file, ",9"),
        ]:
            f.write(f"set terminal {term}\n")
            f.write(f'set output "{out}"\n')
            f.write(f'set title "MC2026 {track} -- CDF of solved instances ({desc})"\n')
            f.write(f'set key bottom right box opaque noenhanced spacing 1.1 font "{keyfont}"\n')
            f.write(("set" if logx else "unset") + " logscale x\n")
            f.write("unset logscale y\n")
            f.write(f"set xtics {xtics}\n" if xtics else "set xtics autofreq\n")
            f.write('set ylabel "Instances solved (cumulative)"\n')
            f.write('set xlabel "CPU time (s)"\n')
            f.write("set grid\n")
            f.write(f"plot [{xmin}:{TIMEOUT}][{yrange}]\\\n")
            f.write(",\\\n".join(plot))
            f.write("\n\n")
    return gp_file, pdf_file, png_file


def display_png(png_file):
    if not os.path.exists(png_file):
        return
    with open(png_file, "rb") as fh:
        img_b64 = base64.b64encode(fh.read()).decode()
    w, h = png_dimensions(png_file)
    print(f"\033]1337;File=inline=1;width={w}px;height={h}px:{img_b64}\a")


def png_dimensions(png_file):
    try:
        with open(png_file, "rb") as fh:
            fh.seek(16)
            w = int.from_bytes(fh.read(4), "big")
            h = int.from_bytes(fh.read(4), "big")
        return w, h
    except OSError:
        return 1000, 750


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-d", "--db", default="results.db")
    ap.add_argument("-o", "--outdir", default=TMP_DIR)
    ap.add_argument("-t", "--track", action="append", default=[],
                    help="only these tracks (repeatable); overrides SKIP_TRACKS")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        sys.exit(f"no such DB: {args.db}")
    os.makedirs(args.outdir, exist_ok=True)
    con = sqlite3.connect(args.db)

    tracks = [r[0] for r in con.execute("SELECT DISTINCT track FROM results ORDER BY 1")]
    if args.track:
        tracks = [t for t in tracks if t in args.track]
    else:
        tracks = [t for t in tracks if t not in SKIP_TRACKS]

    for track in tracks:
        verdicts, _ = check_wrong.analyze(con, track, check_wrong.TOLERANCE)
        entries = []
        for label, solver_type, subtype, config in get_series(con, track):
            times = solved_times(con, track, solver_type, subtype, config)
            if not times:
                continue
            total = attempted(con, track, solver_type, subtype, config)
            v = verdicts.get((solver_type, subtype, config))
            entries.append({
                "label": label,
                "key": (solver_type, subtype, config),
                "times": times,
                "total": total,
                "par2": sum(times) + (total - len(times)) * 2 * TIMEOUT,
                "wrong": len(v["bad"]) if v else 0,
                "check": check_wrong.verdict_of(v)[0] if v else "reference",
                "kinds": solution_kinds(con, track, solver_type, subtype, config),
            })
        if not entries:
            print(f"{track}: nobody solved anything, skipping")
            continue

        plotted = [e for e in entries if not e["wrong"]]
        if len(plotted) > 1:
            vb = virtual_best(con, track, [e["key"] for e in plotted])
            plotted.append(vb)
            entries.append(vb)
        write_data(args.outdir, track, plotted)
        print_table(track, entries)
        print(f"  CSV: {os.path.join(args.outdir, track + '.csv')}")
        for variant in VARIANTS:
            gp_file, pdf_file, png_file = gen_gnuplot(args.outdir, track, plotted, *variant)
            for p in (pdf_file, png_file):
                if os.path.exists(p):
                    os.unlink(p)
            subprocess.run(["gnuplot", gp_file], check=True)
            print(f"\n{BLUE}CDF: instances solved vs. CPU time -- "
                  f"{track} ({variant[4]}){RESET}")
            print(f"  PDF: {pdf_file}  PNG: {png_file}")
            display_png(png_file)

    con.close()


if __name__ == "__main__":
    main()
