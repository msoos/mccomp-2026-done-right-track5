#!/usr/bin/env python3
"""Check every solver's complex counts against ganak-exact. Usage: ./check_wrong.py [-d results.db]"""

import argparse
import math
import os
import re
import sqlite3
import sys
from decimal import Decimal, getcontext, localcontext
from fractions import Fraction

BLUE = "\033[94m"
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
RESET = "\033[0m"

REF_TYPE = "mccomp-ganak-appmc-2026"
REF_SUBTYPE = "mccomp_run_exact.sh"

# relative, i.e. 0.1% -- on |got-ref|/|ref| with |z| = sqrt(re^2 + im^2)
TOLERANCE = Fraction(1, 1000)
# how far the solver's own log10-estimate lines may sit from its printed value,
# absolute, in log10 units
LOG10_ABS_TOLERANCE = Fraction(1, 10**5)

getcontext().prec = 60
sys.set_int_max_str_digits(0)  # arb frac answers run to ~10k digits


class Unparseable(Exception):
    pass


def parse_scalar(s):
    """One real component -> an exact Fraction. Values run to thousands of
    digits and exponents past float range, so nothing here may touch float."""
    if not s:
        raise Unparseable("empty component")
    if "/" in s:
        return Fraction(s)
    if re.fullmatch(r"[+-]?\d+", s):
        return Fraction(int(s))
    with localcontext() as ctx:
        ctx.prec = max(60, len(s) + 10)
        return Fraction(Decimal(s))


def split_complex(s):
    """`a+bi`, `a + bi`, `a + -bi`, `a-bi`, `bi`, `a` -> ("a", "b").

    The separating sign is the last +/- that is neither leading nor part of an
    exponent nor the sign of an already-separated imaginary part, e.g. in
    `4.1e-05-2.3e-07i` only the middle '-' qualifies."""
    t = re.sub(r"\s+", "", s)
    if not t:
        raise Unparseable("empty")
    has_i = t.endswith("i")
    if has_i:
        t = t[:-1]
    cut = -1
    for p in range(1, len(t)):
        if t[p] in "+-" and t[p - 1] not in "eE+-":
            cut = p
    if cut < 0:
        return ("0", t) if has_i else (t, "0")
    if not has_i:
        raise Unparseable(f"two components but no 'i': {s!r}")
    im = t[cut:]
    if len(im) > 1 and im[0] == "+" and im[1] in "+-":
        im = im[1:]  # `a + -bi`: the separator is '+', the sign belongs to b
    return t[:cut], im


def parse_complex(sol, stype):
    try:
        re_s, im_s = split_complex(sol)
        return parse_scalar(re_s), parse_scalar(im_s)
    except Unparseable:
        raise
    except (ValueError, ArithmeticError, ZeroDivisionError) as e:
        raise Unparseable(f"{stype}: {e}") from e


def abs2(z):
    return z[0] * z[0] + z[1] * z[1]


def rel_error2(ref, got):
    """|got-ref|^2 / |ref|^2, exact. None when ref is 0 and got is not.

    Squared throughout: a complex magnitude is a square root, which no exact
    type can hold, and the comparison against a tolerance is unaffected."""
    d = (got[0] - ref[0], got[1] - ref[1])
    if d == (0, 0):
        return Fraction(0)
    r2 = abs2(ref)
    if r2 == 0:
        return None
    return abs2(d) / r2


def to_dec(v, prec=40):
    with localcontext() as ctx:
        ctx.prec = prec
        return Decimal(v.numerator) / Decimal(v.denominator)


def sqrt_frac(v):
    """sqrt of an exact Fraction, as a Decimal, for values far outside float range."""
    if v is None:
        return None
    if v == 0:
        return Decimal(0)
    return to_dec(v).sqrt()


def rel_error(ref, got):
    return sqrt_frac(rel_error2(ref, got))


def component_errors(ref, got):
    """Per-component relative errors; None means "reference is 0, got is not"."""
    out = []
    for r, g in zip(ref, got):
        if r == g:
            out.append(Decimal(0))
        elif r == 0:
            out.append(None)
        else:
            out.append(abs(to_dec((g - r) / r)))
    return out


# mangled-but-recognisable readings of the reference: a solver that lands on one
# of these has a sign/orientation bug, not a counting bug, and saying so is a lot
# more useful than "wrong"
ALIASES = [
    ("the conjugate of the reference", lambda z: (z[0], -z[1])),
    ("the negated reference", lambda z: (-z[0], -z[1])),
    ("the reference with re/im swapped", lambda z: (z[1], z[0])),
    ("the reference with the imaginary part dropped", lambda z: (z[0], Fraction(0))),
]


def diagnose(ref, got, tol2):
    for name, f in ALIASES:
        e = rel_error2(f(ref), got)
        if e is not None and e <= tol2:
            return name
    ra, ga = abs2(ref), abs2(got)
    if ra and ga:
        ratio = sqrt_frac(ga / ra)
        if ratio is not None and (ratio > 100 or ratio < Decimal("0.01")):
            return f"magnitude off by {ratio:.4g}x"
    return None


def fmt_pct(v, digits=6):
    """Percentage string for a Decimal relative error (None -> inf)."""
    if v is None:
        return "inf"
    with localcontext() as ctx:
        ctx.prec = digits + 4
        return f"{v * 100:.{digits}g}%"


def fmt_num(s, keep=52):
    if len(s) <= keep:
        return s
    return f"{s[:keep - 12]}...{s[-9:]}  [{len(s)} chars]"


def fmt_cx(z, digits=14):
    r, i = to_dec(z[0], digits), to_dec(z[1], digits)
    sign = "-" if i < 0 else "+"
    return f"{r:.{digits}g} {sign} {abs(i):.{digits}g}i"


def show(tag, raw, val):
    print(f"      {tag} : {fmt_num(raw)}")
    if "/" in raw or len(raw) > 52:
        print(f"      {' ' * len(tag)} ~ {fmt_cx(val)}")


def load(con, track):
    """Candidates keyed by (solver_type, subtype, config) -- the same key
    create_graphs.py uses -- plus the reference {instance: (value, raw)}."""
    ref, cand, labels = {}, {}, {}
    rows = con.execute(
        "SELECT instance, solver_type, solver_subtype, config, exactness, "
        "       solution_type, solution, log10_real, log10_imag, "
        "       real_negative, imag_negative "
        "FROM results WHERE track=? AND solution IS NOT NULL "
        "ORDER BY instance, solver_type, solver_subtype, config",
        (track,),
    ).fetchall()

    subs = {}
    for _, st, sub, cfg, *_ in rows:
        subs.setdefault(st, set()).add(sub)

    for inst, st, sub, cfg, exactness, stype, sol, l10r, l10i, negr, negi in rows:
        entry = (exactness, stype, sol, l10r, l10i, negr, negi)
        if (st, sub) == (REF_TYPE, REF_SUBTYPE):
            if inst in ref:
                continue
            try:
                ref[inst] = (parse_complex(sol, stype), sol)
            except Unparseable as e:
                print(f"{RED}reference unparseable {inst}: {e}{RESET}", file=sys.stderr)
            continue

        label = st if len(subs[st]) == 1 else f"{st}/{re.sub(r'\.sh$', '', sub or '?')}"
        key = (st, sub, cfg)
        labels[key] = label
        cand.setdefault(key, {}).setdefault(inst, []).append(entry)
    return ref, cand, labels


def check_log10(entry, val):
    """The solver prints log10 of each component next to the value itself;
    a mismatch means its own two outputs disagree."""
    _, _, _, l10r, l10i, negr, negi = entry
    bad = []
    for name, comp, l10, neg in (("real", val[0], l10r, negr),
                                 ("imag", val[1], l10i, negi)):
        if l10 is None:
            continue
        if (comp < 0) != bool(neg):
            bad.append(f"{name}: reported as {'neg' if neg else 'non-neg'}ative "
                       f"but the value is {to_dec(comp, 8):.8g}")
            continue
        if comp == 0:
            if l10 != float("-inf"):
                bad.append(f"{name}: value 0 but log10={l10}")
            continue
        if math.isinf(l10):
            bad.append(f"{name}: log10=-inf but value is not 0")
            continue
        mag = abs(to_dec(comp))
        if abs(mag.log10() - Decimal(repr(l10))) > to_dec(LOG10_ABS_TOLERANCE):
            bad.append(f"{name}: log10={l10} but value gives {mag.log10():.10g}")
    return bad


def analyze(con, track, tolerance):
    """Report keyed by (solver_type, subtype, config). No output."""
    ref, cand, labels = load(con, track)
    if not ref:
        return {}, 0
    tol2 = tolerance * tolerance

    report = {}
    for key in sorted(cand, key=lambda k: labels[k]):
        compared, insts, bad, soft, worst = 0, 0, [], [], Decimal(0)
        for inst in sorted(cand[key]):
            if inst not in ref:
                continue
            ref_val, ref_raw = ref[inst]
            insts += 1
            for entry in cand[key][inst]:
                exactness, stype, sol = entry[0], entry[1], entry[2]
                try:
                    got = parse_complex(sol, stype)
                except Unparseable as e:
                    bad.append(dict(inst=inst, exactness=exactness, stype=stype,
                                    raw=sol, got=None, ref_raw=ref_raw,
                                    ref=ref_val, err=None, note=str(e),
                                    alias=None, comps=None))
                    continue
                compared += 1
                e2 = rel_error2(ref_val, got)
                wrong = e2 is None or e2 > tol2
                err = sqrt_frac(e2)
                if wrong:
                    item = dict(inst=inst, exactness=exactness, stype=stype,
                                raw=sol, got=got, ref_raw=ref_raw, ref=ref_val,
                                err=err, note=None,
                                alias=diagnose(ref_val, got, tol2),
                                comps=component_errors(ref_val, got))
                    # the solver said up front this answer was approximate, so a
                    # deviation is its guarantee working, not a miscount
                    (soft if exactness == "approx" else bad).append(item)
                if err is not None and err > worst:
                    worst = err
        report[key] = {"compared": compared, "insts": insts, "bad": bad,
                       "soft": soft, "worst": worst, "label": labels[key],
                       "solved": len(cand[key])}
    return report, len(ref)


def self_consistency(con, track):
    """log10-estimate lines vs. the printed value, for every solver including
    the reference."""
    rows = con.execute(
        "SELECT instance, solver_type, solver_subtype, config, exactness, "
        "       solution_type, solution, log10_real, log10_imag, "
        "       real_negative, imag_negative "
        "FROM results WHERE track=? AND solution IS NOT NULL ORDER BY 2, 3, 1",
        (track,),
    ).fetchall()
    out = {}
    for inst, st, sub, _, *rest in rows:
        entry = (rest[0], rest[1], rest[2], rest[3], rest[4], rest[5], rest[6])
        label = f"{st}/{re.sub(r'\.sh$', '', sub or '?')}"
        stat = out.setdefault(label, {"n": 0, "bad": []})
        stat["n"] += 1
        try:
            val = parse_complex(entry[2], entry[1])
        except Unparseable as e:
            stat["bad"].append((inst, [str(e)]))
            continue
        problems = check_log10(entry, val)
        if problems:
            stat["bad"].append((inst, problems))
    return out


def verdict_of(r):
    if not r["compared"]:
        return "no overlap", YELLOW
    if r["bad"]:
        return "WRONG", RED
    if r["soft"]:
        return "OK (approx dev.)", YELLOW
    return "OK", GREEN


def check_track(con, track, tolerance):
    print(f"\n{BLUE}{'=' * 78}{RESET}")
    print(f"{BLUE}{track}  --  complex answers, tolerance "
          f"{fmt_pct(to_dec(tolerance), 3)} on |got-ref|/|ref|, "
          f"|z| = sqrt(re^2+im^2){RESET}")
    print(f"{BLUE}{'=' * 78}{RESET}")

    report, nref = analyze(con, track, tolerance)
    if not report:
        print(f"  {YELLOW}no reference results ({REF_TYPE}/{REF_SUBTYPE}) -- skipping{RESET}")
        return {}
    print(f"  reference: {REF_TYPE}/{REF_SUBTYPE}, {nref} instances solved")

    w = max(len(r["label"]) for r in report.values())
    print(f"\n  {'solver':<{w}} {'solved':>7} {'checked':>8} {'no ref':>7} {'checks':>7}"
          f" {'wrong':>6} {'approx':>7} {'max rel.err':>14}  verdict")
    print("  " + "-" * (w + 76))
    for key in sorted(report, key=lambda k: (-len(report[k]["bad"]), report[k]["label"])):
        r = report[key]
        verdict, col = verdict_of(r)
        noref = r["solved"] - r["insts"]
        print(f"  {r['label']:<{w}} {r['solved']:>7} {r['insts']:>8} {noref:>7} "
              f"{r['compared']:>7} {len(r['bad']):>6} {len(r['soft']):>7} "
              f"{fmt_pct(r['worst']):>14}  {col}{verdict}{RESET}")

    for key in sorted(report, key=lambda k: report[k]["label"]):
        r = report[key]
        for kind, items in (("WRONG", r["bad"]), ("approx deviation", r["soft"])):
            if items:
                print_cases(r["label"], kind, items, r["compared"])
    return report


def print_cases(label, kind, items, compared):
    col = RED if kind == "WRONG" else YELLOW
    print(f"\n  {col}{kind}: {label} -- {len(items)} of {compared}{RESET}")
    for it in items:
        tag = f" [{it['exactness']} {it['stype']}]"
        print(f"    {it['inst']}{tag}")
        if it["note"]:
            print(f"      {RED}unparseable: {it['note']}{RESET}")
            print(f"      got      : {fmt_num(it['raw'])}")
            continue
        show("expected", it["ref_raw"], it["ref"])
        show("got     ", it["raw"], it["got"])
        cr, ci = it["comps"]
        print(f"      rel.err  : {fmt_pct(it['err'])}   "
              f"(real {fmt_pct(cr, 4)}, imag {fmt_pct(ci, 4)})")
        if it["alias"]:
            print(f"      {YELLOW}looks like: {it['alias']}{RESET}")


def print_self_consistency(stats):
    print(f"\n{BLUE}{'=' * 78}{RESET}")
    print(f"{BLUE}self-consistency: log10-estimate lines vs. the printed value{RESET}")
    print(f"{BLUE}{'=' * 78}{RESET}")
    w = max(len(k) for k in stats)
    for label in sorted(stats):
        s = stats[label]
        col = RED if s["bad"] else GREEN
        print(f"  {label:<{w}} {s['n']:>5} answers  "
              f"{col}{len(s['bad'])} inconsistent{RESET}")
    for label in sorted(stats):
        for inst, problems in stats[label]["bad"]:
            print(f"    {RED}{label} {inst}{RESET}")
            for p in problems:
                print(f"      {p}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-d", "--db", default="results.db")
    ap.add_argument("-t", "--track", action="append", default=[],
                    help="only these tracks (repeatable)")
    ap.add_argument("--tolerance", type=float, default=float(TOLERANCE * 100),
                    help="percent relative error allowed on |got-ref|/|ref| "
                         f"(default {float(TOLERANCE * 100):g})")
    ap.add_argument("--no-self-check", action="store_true",
                    help="skip the log10-estimate consistency section")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        sys.exit(f"no such DB: {args.db}")
    tol = Fraction(args.tolerance).limit_denominator(10**12) / 100
    con = sqlite3.connect(args.db)

    tracks = [r[0] for r in con.execute("SELECT DISTINCT track FROM results ORDER BY 1")]
    if args.track:
        tracks = [t for t in tracks if t in args.track]

    guilty = []
    for track in tracks:
        rep = check_track(con, track, tol)
        for r in rep.values():
            if r["bad"]:
                guilty.append((track, r["label"], len(r["bad"]), r["compared"]))
        if not args.no_self_check:
            stats = self_consistency(con, track)
            if stats:
                print_self_consistency(stats)
    con.close()

    print(f"\n{BLUE}{'=' * 78}{RESET}")
    if guilty:
        print(f"{RED}SUMMARY: {len(guilty)} solver/track pairs disagree with "
              f"{REF_TYPE}/{REF_SUBTYPE}{RESET}")
        for track, label, n, tot in guilty:
            print(f"  {RED}{track:<14} {label:<42} {n} of {tot}{RESET}")
    else:
        print(f"{GREEN}SUMMARY: no solver disagrees with "
              f"{REF_TYPE}/{REF_SUBTYPE}{RESET}")
    return 1 if guilty else 0


if __name__ == "__main__":
    sys.exit(main())
