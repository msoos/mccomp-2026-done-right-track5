set terminal pdfcairo size 45cm,32cm background "#d0d0d0"
set output "tmp/cdf-track5B-amc-tail.pdf"
set title "MC2026 track5B-amc -- CDF of solved instances (from 300s, linear time)"
set key bottom right box opaque noenhanced spacing 1.1 font ",22"
unset logscale x
unset logscale y
set xtics 300, 300, 3600
set ylabel "Instances solved (cumulative)"
set xlabel "CPU time (s)"
set grid
plot [300.0:3600.0][*:*]\
"tmp/track5B-amc-Virtual_Best.cdf" u 2:1 with linespoints lc rgb "#000000" lw 2 pt 6 ps 0.5 title "Virtual Best (50)",\
"tmp/track5B-amc-d4.cdf" u 2:1 with linespoints lc rgb "#e6194b" lw 2 pt 1 ps 0.5 title "d4 (49)",\
"tmp/track5B-amc-mccomp-ganak-appmc-2026_approx.cdf" u 2:1 with linespoints lc rgb "#3cb44b" lw 2 pt 2 ps 0.5 title "mccomp-ganak-appmc-2026/approx (49)",\
"tmp/track5B-amc-mccomp-ganak-appmc-2026_exact.cdf" u 2:1 with linespoints lc rgb "#4363d8" lw 2 pt 3 ps 0.5 title "mccomp-ganak-appmc-2026/exact (44)"

set terminal pngcairo size 1000,750 background "#d0d0d0"
set output "tmp/cdf-track5B-amc-tail.png"
set title "MC2026 track5B-amc -- CDF of solved instances (from 300s, linear time)"
set key bottom right box opaque noenhanced spacing 1.1 font ",9"
unset logscale x
unset logscale y
set xtics 300, 300, 3600
set ylabel "Instances solved (cumulative)"
set xlabel "CPU time (s)"
set grid
plot [300.0:3600.0][*:*]\
"tmp/track5B-amc-Virtual_Best.cdf" u 2:1 with linespoints lc rgb "#000000" lw 2 pt 6 ps 0.5 title "Virtual Best (50)",\
"tmp/track5B-amc-d4.cdf" u 2:1 with linespoints lc rgb "#e6194b" lw 2 pt 1 ps 0.5 title "d4 (49)",\
"tmp/track5B-amc-mccomp-ganak-appmc-2026_approx.cdf" u 2:1 with linespoints lc rgb "#3cb44b" lw 2 pt 2 ps 0.5 title "mccomp-ganak-appmc-2026/approx (49)",\
"tmp/track5B-amc-mccomp-ganak-appmc-2026_exact.cdf" u 2:1 with linespoints lc rgb "#4363d8" lw 2 pt 3 ps 0.5 title "mccomp-ganak-appmc-2026/exact (44)"

