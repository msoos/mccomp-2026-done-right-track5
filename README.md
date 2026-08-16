# MC2026 track5B-amc results: extraction, verification, graphs

Same tooling as `../Tracks1-2b-3-4`, for the single complex-weighted track. The
answers here are **complex numbers**, which changes both how a run is parsed and what
"wrong" means.

## Requirements

Python 3, `gnuplot` for the plots, and `aha` plus `perl` for the HTML report.

```bash
sudo apt install python3 gnuplot aha perl
```

## The data

Unpack the archives in place:

```bash
for f in *.tar.gz; do tar xzf "$f"; done
```

That yields one directory per configuration, laid out as:

```
config<N>/instance<M>/run1/{start.sh,stdout.log,varfile.log,node_info.log,perf.log,runsolver.log}
```

Unlike Tracks 1-4 the directory names carry no solver or instance identity — `config4`
and `instance12` mean nothing on their own. Both come out of the generated `start.sh`:
the `cp -r .../solvers/mc2026/<X>/*` line names the solver, and the `runsolver` line
names the wrapper script and the CNF. For this competition that resolves to:

| config | solver_type | solver_subtype |
| --- | --- | --- |
| `config4` | `d4` | `run.sh` |
| `config6` | `mccomp-ganak-appmc-2026` | `mccomp_run_exact.sh` (the reference) |
| `config7` | `mccomp-ganak-appmc-2026` | `mccomp_run_approx.sh` |

Also unlike Tracks 1-4, the solver's stdout carries no timestamps, so times come from
`varfile.log` (whole-run CPU/wall) rather than from the answer line.

## Answer format

```
s SATISFIABLE
c s type amc-complex
c s log10-estimate-real -3.15112395e+01
c s log10-estimate-imag -inf
c s exact arb frac 15632636.../50730807... + 0i
c s pac guarantees epsilon: 0 delta: 8.60261737e-33
```

Three formats appear, at wildly different precisions, and they are **not written
consistently**:

| format | example | note |
| --- | --- | --- |
| `arb frac` | `a/b + -c/di` | exact rationals, up to ~260k digits |
| `arb float` | `0.4764-1.43e-35i` | ~21 significant digits, **no spaces** |
| `quadruple float` | `5.00e-01 + -6.48e-21i` | 9 significant digits |

`log10-estimate-<part>` is `log10` of that component; `neglog10-estimate-<part>` is
the same thing for a **negative** component (so the sign lives in the key name, not
the number). `-inf` means the component is exactly 0.

## Scripts

### `extract_results.py` — logs to SQLite

```bash
./extract_results.py . -o results.db
```

One row per run, 300 rows here. Runs that produced no answer still get a row, with
NULL time and solution. **The solution is stored as one TEXT blob, exactly as
printed** — splitting it into real and imaginary is the checker's job, and the values
are far outside float range in both directions.

Columns of table `results`:

| column | meaning |
| --- | --- |
| `id` | row number, autoincrement |
| `solver_type` | solver directory from `start.sh` |
| `solver_subtype` | wrapper script from `start.sh`, the variant |
| `config` | `config<N>` directory, the run identity |
| `run` | `run<K>` directory |
| `track` | competition track, `track5B-amc` |
| `instance` | CNF filename |
| `status` | `SATISFIABLE` / `UNSATISFIABLE` / NULL |
| `cpu_time`, `wall_time` | `CPUTIME` / `WCTIME` from `varfile.log` |
| `answer_type` | `c s type`, i.e. `amc-complex` |
| `exactness` | `exact` or `approx`, solver's own claim |
| `solution_type` | `arb frac`, `arb float`, `quadruple float` |
| `solution` | the complex count, always TEXT |
| `log10_real`, `log10_imag` | `log10` of the component's magnitude, `-inf` if 0 |
| `real_negative`, `imag_negative` | 1 when reported via `neglog10-estimate-*` |
| `pac_epsilon`, `pac_delta` | the `pac guarantees` line |
| `timeout`, `memout` | 1 if runsolver hit the limit |
| `exit_status`, `signal` | `RETCODE` / `SIGNAL` |
| `max_vm_kib` | peak virtual memory, KiB |
| `log_path` | path to `stdout.log` |

A solver run is identified by `(solver_type, solver_subtype, config)`.

### `check_wrong.py` — verify against ganak-exact

```bash
./check_wrong.py [--tolerance 0.1] [--no-self-check]
```

Treats `mccomp-ganak-appmc-2026/mccomp_run_exact.sh` as ground truth. Exits 1 if
anything is wrong.

**Splitting `a+bi`.** The separating sign is the last `+`/`-` that is not leading, not
part of an exponent, and not the sign of an already-separated imaginary part. All four
guards are needed by real output in this data: `4.1e-05-2.3e-07i` (exponent signs),
`5.00e-01 + -6.48e-21i` (`+` separator, `-` value), `-4.96e-06-8.26e-04i` (leading
sign), `15/64 + 0i` (no exponent at all).

**Comparing.** Both components become exact `Fraction`s and the error is the complex
relative error

```
|got - ref| / |ref|,   |z| = sqrt(re^2 + im^2)
```

with the default tolerance 0.1%. It is evaluated **squared** — `|got-ref|^2/|ref|^2`
against `tolerance^2` — because a magnitude is a square root, which no exact type can
hold; squaring keeps the whole comparison in exact rational arithmetic and does not
change the outcome. The square root is taken only for display, via `Decimal`.

Using the magnitude rather than comparing components independently is deliberate: an
imaginary part of `1e-35` next to a real part of `0.47` is noise below the precision
of the answer, and a per-component check would fail every solver over it.

Values reported as `approx` are listed separately and not counted as miscounts. The
`no ref` column counts answers ganak-exact never produced, so nothing can be compared
against — reference coverage bounds what can be checked at all.

**Diagnosing.** A wrong answer that is a recognisable mangling of the reference —
conjugated, negated, re/im swapped, imaginary part dropped, or off by a constant
factor — is labelled as such, since that is a sign or orientation bug rather than a
counting bug.

**Self-consistency.** Every answer is also checked against the solver's *own*
`log10-estimate` lines: sign, `-inf`-versus-zero, and `log10` of the printed magnitude
to within `1e-5` absolute. This needs no reference, so it covers the reference solver
too, and it catches a solver whose two outputs disagree. `--no-self-check` skips it.

### `create_graphs.py` — CDF plots and stats tables

```bash
./create_graphs.py [-o tmp]
```

Runs `check_wrong.analyze()`, **drops miscounting solvers from the plots** (they stay
in the table with a red `WRONG (n)` flag), and writes into `tmp/`:

- `track5B-amc.csv` — combined `track,solver,num_solved,cpu_time`
- `track5B-amc-<solver>.cdf` — per-series gnuplot data
- `cdf-track5B-amc.{png,pdf}` — log x, full range
- `cdf-track5B-amc-tail.{png,pdf}` — linear x from 300s, where solvers separate

The `float` / `rational` columns split answers by whether they were carried exactly
(`arb frac`) or in a floating format. PNGs print inline in terminals supporting the
iTerm2 image protocol. Curves are held flat to the timeout, so a solver whose last
solve predates the tail plot's start still shows.

Knobs at the top: `SKIP_TRACKS`, `SKIP_SERIES`, `TAIL_START`, `TIMEOUT`.

### `make_report.sh` — everything as one HTML file

```bash
./make_report.sh [out.html] [shared args, e.g. -d results.db]
```

Runs both Python scripts and converts the coloured output and inline graphs into a
self-contained `tmp/report.html`. Args are passed to both scripts, so only their
shared flags (`-d`, `-t`) work here.

## Regenerating everything

```bash
./extract_results.py . -o results.db
./make_report.sh
```

`tmp/` is committed, not ignored: `.github/workflows/pages.yml` publishes it to GitHub
Pages on every push to `main`, with `tmp/report.html` as the site's `index.html`. So
regenerate and commit `tmp/` for the published page to change.
