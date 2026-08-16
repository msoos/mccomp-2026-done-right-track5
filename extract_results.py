#!/usr/bin/env python3
"""Extract MC2026 Track5B (complex AMC) runs into an SQLite DB. Usage: ./extract_results.py [ROOT] [-o results.db]"""

import argparse
import os
import re
import sqlite3
import sys

# the value itself contains spaces ("a + bi"), so the type words are pinned down
# by being alphabetic and the value by starting with a digit/sign
SOL_RE = re.compile(
    r"^c s (?P<kind>exact|approx) (?P<stype>[A-Za-z][A-Za-z ]*?) (?P<val>[-+0-9.].*?)\s*$"
)
LOG10_RE = re.compile(r"^c s (?P<neg>neg)?log10-estimate-(?P<part>real|imag) (?P<val>\S+)\s*$")
TYPE_RE = re.compile(r"^c s type (?P<t>\S+)\s*$")
PAC_RE = re.compile(r"^c s pac guarantees epsilon:\s*(?P<eps>\S+)\s+delta:\s*(?P<delta>\S+)\s*$")
STATUS_RE = re.compile(r"^s (?P<st>SATISFIABLE|UNSATISFIABLE|UNKNOWN)\s*$")

SOLVER_RE = re.compile(r"^cp -r \S*/solvers/mc2026/(?P<type>[^/]+)/\*")
RUNSOLVER_RE = re.compile(r"^env .*?/runsolver .*? (?P<script>\S+\.sh) (?P<cnf>\S+\.cnf) ")
INPUT_RE = re.compile(r"^Input:\s*(?P<path>\S+)\s*$")
COMP_DIR_RE = re.compile(r"mc2026-(?P<track>track\S+?)_competition")

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    id             INTEGER PRIMARY KEY,
    solver_type    TEXT    NOT NULL,
    solver_subtype TEXT,
    config         TEXT    NOT NULL,
    run            TEXT    NOT NULL,
    track          TEXT    NOT NULL,
    instance       TEXT    NOT NULL,
    status         TEXT,
    cpu_time       REAL,
    wall_time      REAL,
    answer_type    TEXT,
    exactness      TEXT,
    solution_type  TEXT,
    solution       TEXT,
    log10_real     REAL,
    log10_imag     REAL,
    real_negative  INTEGER,
    imag_negative  INTEGER,
    pac_epsilon    TEXT,
    pac_delta      TEXT,
    timeout        INTEGER,
    memout         INTEGER,
    exit_status    INTEGER,
    signal         INTEGER,
    max_vm_kib     INTEGER,
    log_path       TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_res_lookup ON results(track, solver_type, instance);
CREATE INDEX IF NOT EXISTS idx_res_solver ON results(solver_type, solver_subtype, config);
CREATE INDEX IF NOT EXISTS idx_res_inst   ON results(instance);
"""

COLS = [
    "solver_type", "solver_subtype", "config", "run", "track", "instance",
    "status", "cpu_time", "wall_time", "answer_type", "exactness",
    "solution_type", "solution", "log10_real", "log10_imag", "real_negative",
    "imag_negative", "pac_epsilon", "pac_delta", "timeout", "memout",
    "exit_status", "signal", "max_vm_kib", "log_path",
]


def parse_start(path):
    """solver_type/subtype/instance/track live only in the generated start.sh."""
    out: dict[str, object] = {"solver_type": None, "solver_subtype": None,
                              "instance": None, "track": None}
    try:
        with open(path, errors="replace") as f:
            for line in f:
                line = line.strip()
                m = SOLVER_RE.match(line)
                if m:
                    out["solver_type"] = m["type"]
                    continue
                m = RUNSOLVER_RE.match(line)
                if m:
                    out["solver_subtype"] = os.path.basename(m["script"])
                    out["instance"] = os.path.basename(m["cnf"])
                    continue
                if line.startswith("cp /proj/") or line.startswith("cp /"):
                    m = COMP_DIR_RE.search(line)
                    if m:
                        out["track"] = m["track"]
    except OSError:
        pass
    return out


def parse_node_info(path):
    out: dict[str, object] = {"instance": None, "track": None}
    try:
        with open(path, errors="replace") as f:
            for line in f:
                m = INPUT_RE.match(line.strip())
                if not m:
                    continue
                out["instance"] = re.sub(r"\.(xz|gz|bz2|lzma)$", "",
                                         os.path.basename(m["path"]))
                t = COMP_DIR_RE.search(m["path"])
                if t:
                    out["track"] = t["track"]
    except OSError:
        pass
    return out


VAR_KEYS = {"CPUTIME": "cpu_time", "WCTIME": "wall_time", "TIMEOUT": "timeout",
            "MEMOUT": "memout", "RETCODE": "exit_status", "SIGNAL": "signal",
            "MAXVM": "max_vm_kib"}


def parse_vars(path):
    out: dict[str, object] = {v: None for v in VAR_KEYS.values()}
    try:
        with open(path, errors="replace") as f:
            for line in f:
                if line.startswith("#") or "=" not in line:
                    continue
                k, v = line.strip().split("=", 1)
                if k not in VAR_KEYS:
                    continue
                if k in ("TIMEOUT", "MEMOUT"):
                    out[VAR_KEYS[k]] = 1 if v.strip().lower() == "true" else 0
                elif k in ("CPUTIME", "WCTIME"):
                    out[VAR_KEYS[k]] = float(v)
                else:
                    try:
                        out[VAR_KEYS[k]] = int(v)
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def to_float(s):
    try:
        return float(s)
    except ValueError:
        return None


def parse_stdout(path):
    out: dict[str, object] = {"status": None, "answer_type": None, "exactness": None,
                              "solution_type": None, "solution": None,
                              "log10_real": None, "log10_imag": None,
                              "real_negative": None, "imag_negative": None,
                              "pac_epsilon": None, "pac_delta": None}
    extra = 0
    try:
        f = open(path, errors="replace")
    except OSError:
        return out, extra
    with f:
        for line in f:
            if not line.startswith(("c s ", "s ")):
                continue
            line = line.rstrip("\n")
            m = STATUS_RE.match(line)
            if m:
                out["status"] = m["st"]
                continue
            m = TYPE_RE.match(line)
            if m:
                out["answer_type"] = m["t"]
                continue
            m = LOG10_RE.match(line)
            if m:
                out[f"log10_{m['part']}"] = to_float(m["val"])
                out[f"{m['part']}_negative"] = 1 if m["neg"] else 0
                continue
            m = PAC_RE.match(line)
            if m:
                out["pac_epsilon"], out["pac_delta"] = m["eps"], m["delta"]
                continue
            m = SOL_RE.match(line)
            if m:
                if out["solution"] is not None:
                    extra += 1
                    continue
                out["exactness"] = m["kind"]
                out["solution_type"] = m["stype"].strip()
                out["solution"] = m["val"].strip()
    return out, extra


def walk(root):
    for dirpath, dirnames, filenames in os.walk(root):
        if "stdout.log" in filenames and "start.sh" in filenames:
            dirnames[:] = []
            yield dirpath


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?", default=".")
    ap.add_argument("-o", "--out", default="results.db")
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    if os.path.exists(args.out):
        os.remove(args.out)
    db = sqlite3.connect(args.out)
    db.executescript(SCHEMA)

    rows, n_runs, n_nosol, n_extra = [], 0, 0, 0
    for dirpath in sorted(walk(root)):
        rel = os.path.relpath(dirpath, root)
        parts = rel.split(os.sep)
        if len(parts) < 3:
            print(f"skip (unexpected layout): {rel}", file=sys.stderr)
            continue
        config, run = parts[-3], parts[-1]

        base: dict[str, object] = dict(config=config, run=run,
                                       log_path=os.path.join(rel, "stdout.log"))
        base.update(parse_start(os.path.join(dirpath, "start.sh")))
        ni = parse_node_info(os.path.join(dirpath, "node_info.log"))
        for k, v in ni.items():
            if base.get(k) is None:
                base[k] = v
        base.update(parse_vars(os.path.join(dirpath, "varfile.log")))
        sol, extra = parse_stdout(os.path.join(dirpath, "stdout.log"))
        base.update(sol)
        n_extra += extra

        missing = [k for k in ("solver_type", "track", "instance") if not base.get(k)]
        if missing:
            print(f"skip ({', '.join(missing)} unknown): {rel}", file=sys.stderr)
            continue

        n_runs += 1
        if base["solution"] is None:
            n_nosol += 1
        rows.append(tuple(base[c] for c in COLS))

    db.executemany(
        f"INSERT INTO results ({','.join(COLS)}) VALUES ({','.join('?' * len(COLS))})",
        rows,
    )
    db.commit()
    if n_extra:
        print(f"warning: {n_extra} extra solution lines ignored", file=sys.stderr)
    print(f"{n_runs} runs -> {len(rows)} rows ({n_nosol} with no solution) in {args.out}")
    db.close()


if __name__ == "__main__":
    main()
