"""Charts and infographics for the paper, driven by the queue simulator."""
import json, os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
from sim import sim
from common import ASSETS, HEX, OK, BAD, ACC, WARN, PURPLE, ORANGE, TEAL, GRAY, FG, MUTED, LINE, CARD

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.edgecolor": HEX(LINE), "axes.labelcolor": HEX(FG),
                     "xtick.color": HEX(MUTED), "ytick.color": HEX(MUTED), "axes.titleweight": "bold",
                     "axes.titlesize": 13, "figure.dpi": 110, "savefig.bbox": "tight", "axes.grid": True,
                     "grid.color": "#eaeef2", "grid.linewidth": .8})
C_OK, C_BAD, C_ACC, C_WARN, C_P, C_O, C_T, C_G = map(HEX, (OK, BAD, ACC, WARN, PURPLE, ORANGE, TEAL, GRAY))

# Atlas case-study baseline (see paper §8)
CASE = dict(lam=15, hours=10, T=45, Tsd=5, p_bad=0.03, p_flake=0.02)
FINAL = dict(C=24, strict=False, mn=3, mx=8, wait=10, timeout=60)
SEEDS = (1, 2, 3)
DAYS = 15
RESULTS = {}


def avg(**kw):
    rs = [sim(seed=s, days=DAYS, **kw) for s in SEEDS]
    return {k: sum(r[k] for r in rs) / len(rs) for k in rs[0] if isinstance(rs[0][k], (int, float))}


def save(fig, name):
    fig.savefig(os.path.join(ASSETS, name), facecolor="white"); plt.close(fig)


def h(x):
    return x / 60.0


# ---------------------------------------------------------------- 1 capacity
def capacity():
    T = np.linspace(10, 90, 81)
    fig, ax = plt.subplots(figsize=(9, 4.6))
    ax.plot(T, 60 / (T + 15), color=C_WARN, lw=2.5, label="Require up-to-date (serial: CI + ~15 min author reaction)")
    for C, col in ((8, C_P), (24, C_OK)):
        ax.plot(T, C * 60 / T, color=col, lw=2.5, label=f"Merge queue, build concurrency {C} (ceiling, no failures)")
    ax.plot(T, 24 * 60 / T / 1.7, color=C_OK, lw=2, ls="--", label="Merge queue, concurrency 24, at 1.7 builds per merged PR")
    ax.axhline(15, color=C_BAD, lw=1.8, ls=":"); ax.text(88, 16, "Atlas demand: 15 PRs/hour", color=C_BAD, ha="right", fontweight="bold")
    ax.axvline(45, color=HEX(MUTED), lw=1, ls="--"); ax.text(46, 52, "Atlas CI = 45 min", color=HEX(MUTED))
    ax.set_ylim(0, 60); ax.set_xlabel("Required CI duration (minutes)"); ax.set_ylabel("Max merges per hour")
    ax.set_title("Merge capacity: serial up-to-date merging vs a merge queue"); ax.legend(loc="upper right", fontsize=9, frameon=False)
    save(fig, "chart-capacity.png")


# ---------------------------------------------------------------- 2 concurrency sweep
def concurrency():
    Cs = [6, 8, 10, 12, 16, 20, 24, 32, 40]
    rows = [avg(**{**CASE, **FINAL, "C": C}) for C in Cs]
    RESULTS["concurrency"] = [{"C": C, **{k: round(r[k], 1) for k in ("wait_p50", "wait_p90", "builds_per_pr", "wasted_pct", "depth_max")}} for C, r in zip(Cs, rows)]
    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4.4))
    a.plot(Cs, [h(r["wait_p50"]) for r in rows], "-o", color=C_ACC, lw=2.5, label="median (p50)")
    a.plot(Cs, [h(r["wait_p90"]) for r in rows], "-o", color=C_P, lw=2.5, label="p90")
    a.set_yscale("log"); a.set_xlabel("Build concurrency"); a.set_ylabel("Queue wait, enqueue → merged (hours, log)")
    a.axvspan(5, 11.25, color=C_BAD, alpha=.08); a.text(6.2, h(max(r["wait_p90"] for r in rows)) * .6, "below λ×T = 11.25\nqueue never drains", color=C_BAD, fontsize=9)
    a.axvline(24, color=C_OK, ls="--"); a.text(24.6, h(rows[0]["wait_p50"]) * .5, "Atlas: 24", color=C_OK, fontweight="bold")
    a.set_title("Wait time vs build concurrency"); a.legend(frameon=False)
    b.bar([str(c) for c in Cs], [r["builds_per_pr"] for r in rows], color=C_T)
    for i, r in enumerate(rows):
        b.text(i, r["builds_per_pr"] + .03, f"{r['wasted_pct']:.0f}%\nwasted", ha="center", fontsize=8, color=HEX(MUTED))
    b.set_ylim(0, max(r["builds_per_pr"] for r in rows) * 1.3)
    b.set_xlabel("Build concurrency"); b.set_ylabel("CI builds per merged PR"); b.set_title("CI cost vs build concurrency")
    fig.suptitle("Atlas simulation · 15 PRs/h · 45-min CI · 3% broken + 2% flaky", color=HEX(MUTED), fontsize=10, y=1.02)
    save(fig, "chart-concurrency.png")


# ---------------------------------------------------------------- 3 failure-rate heatmap
def heatmap():
    Cs = [12, 16, 20, 24, 32, 40]
    fr = [(0, 0), (.01, .005), (.02, .01), (.03, .02), (.05, .03), (.08, .04)]
    M = np.array([[avg(**{**CASE, **FINAL, "C": C, "p_bad": pb, "p_flake": pf})["wait_p50"] for C in Cs] for pb, pf in fr])
    RESULTS["heatmap"] = {"C": Cs, "fail": [f"{pb*100:g}%+{pf*100:g}%" for pb, pf in fr], "p50": M.round(0).tolist()}
    fig, ax = plt.subplots(figsize=(9, 4.8))
    im = ax.imshow(np.log10(M), cmap="RdYlGn_r", aspect="auto", vmin=np.log10(45), vmax=np.log10(600))
    for i in range(len(fr)):
        for j in range(len(Cs)):
            v = M[i, j]; ax.text(j, i, f"{v/60:.1f} h" if v >= 90 else f"{v:.0f} m", ha="center", va="center", fontsize=10, fontweight="bold", color="black")
    ax.set_xticks(range(len(Cs)), [str(c) for c in Cs]); ax.set_yticks(range(len(fr)), [f"{pb*100:g}% broken + {pf*100:g}% flaky" for pb, pf in fr])
    ax.set_xlabel("Build concurrency"); ax.grid(False)
    ax.add_patch(plt.Rectangle((Cs.index(24) - .5, 3 - .5), 1, 1, fill=False, ec="black", lw=2.5))
    ax.set_title("Median queue wait: failure rate matters more than concurrency")
    save(fig, "chart-heatmap.png")


# ---------------------------------------------------------------- 4 strict vs lenient
def strictness():
    fl = [0, .01, .02, .04, .06, .08]
    on = [avg(**{**CASE, **FINAL, "strict": True, "p_flake": f}) for f in fl]
    off = [avg(**{**CASE, **FINAL, "strict": False, "p_flake": f}) for f in fl]
    RESULTS["strict"] = [{"flake": f, "on_p50": round(a["wait_p50"]), "off_p50": round(b["wait_p50"]), "on_evict": round(a["evict_per_day"], 1), "off_evict": round(b["evict_per_day"], 1)} for f, a, b in zip(fl, on, off)]
    x = np.arange(len(fl)); w = .38
    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4.2))
    a.bar(x - w / 2, [r["wait_p50"] for r in on], w, color=C_WARN, label="ON (strict)")
    a.bar(x + w / 2, [r["wait_p50"] for r in off], w, color=C_OK, label="OFF (lenient)")
    a.set_xticks(x, [f"{f*100:g}%" for f in fl]); a.set_xlabel("Flaky failure rate per build"); a.set_ylabel("Median wait (min)")
    a.set_title("Median wait"); a.legend(frameon=False)
    b.bar(x - w / 2, [r["evict_per_day"] for r in on], w, color=C_WARN, label="ON (strict)")
    b.bar(x + w / 2, [r["evict_per_day"] for r in off], w, color=C_OK, label="OFF (lenient)")
    b.set_xticks(x, [f"{f*100:g}%" for f in fl]); b.set_xlabel("Flaky failure rate per build"); b.set_ylabel("PRs evicted per day")
    b.set_title("Evictions (each one restarts the queue behind it)"); b.legend(frameon=False)
    fig.suptitle("'Only merge non-failing pull requests': ON vs OFF (Atlas, concurrency 24)", fontweight="bold", y=1.03)
    save(fig, "chart-non-failing.png")


# ---------------------------------------------------------------- 5 merge limits
def limits():
    cfgs = [(1, 1, 0), (1, 3, 0), (1, 8, 0), (2, 8, 10), (3, 8, 10), (5, 8, 15), (5, 8, 30)]
    rs = [avg(**{**CASE, **FINAL, "mn": a, "mx": b, "wait": w}) for a, b, w in cfgs]
    RESULTS["limits"] = [{"min": a, "max": b, "wait": w, "deploys": round(r["deploys_per_day"], 1), "p50": round(r["wait_p50"]), "batch": round(r["avg_batch"], 2)} for (a, b, w), r in zip(cfgs, rs)]
    lab = [f"min {a}\nmax {b}\nwait {w}" for a, b, w in cfgs]
    fig, ax = plt.subplots(figsize=(10, 4.4)); x = np.arange(len(cfgs))
    cols = [C_OK if (a, b, w) == (3, 8, 10) else C_ACC for a, b, w in cfgs]
    ax.bar(x, [r["deploys_per_day"] for r in rs], color=cols)
    for i, r in enumerate(rs):
        ax.text(i, r["deploys_per_day"] + 2, f"{r['deploys_per_day']:.0f}/day\n{r['avg_batch']:.1f} PRs each", ha="center", fontsize=8.5)
    ax.set_xticks(x, lab, fontsize=9); ax.set_ylabel("Merges (= deploys) to main per day"); ax.set_ylim(0, max(r["deploys_per_day"] for r in rs) * 1.25)
    ax2 = ax.twinx(); ax2.plot(x, [r["wait_p50"] for r in rs], "-o", color=C_BAD, lw=2); ax2.set_ylabel("Median wait (min)", color=C_BAD)
    ax2.set_ylim(0, max(r["wait_p50"] for r in rs) * 1.6); ax2.grid(False); ax2.spines["right"].set_visible(True)
    ax.set_title("Merge limits trade deploy frequency for a little latency")
    save(fig, "chart-merge-limits.png")


# ---------------------------------------------------------------- 6 jumps
def jumps():
    pj = [0, .01, .02, .05, .10]
    rs = [avg(**{**CASE, **FINAL, "p_jump": p}) for p in pj]
    RESULTS["jumps"] = [{"p": p, "p50": round(r["wait_p50"]), "p90": round(r["wait_p90"]), "builds": round(r["builds_per_pr"], 2)} for p, r in zip(pj, rs)]
    fig, ax = plt.subplots(figsize=(9, 4)); x = np.arange(len(pj))
    ax.bar(x - .2, [r["wait_p50"] for r in rs], .4, color=C_ACC, label="median wait (min)")
    ax.bar(x + .2, [r["wait_p90"] for r in rs], .4, color=C_P, label="p90 wait (min)")
    for i, r in enumerate(rs):
        ax.text(i, r["wait_p90"] + 8, f"{r['builds_per_pr']:.2f} builds/PR", ha="center", fontsize=8.5, color=HEX(MUTED))
    ax.set_xticks(x, [f"{p*100:g}% of PRs jump" for p in pj]); ax.legend(frameon=False); ax.set_ylabel("minutes")
    ax.set_title("Every jump rebuilds every in-flight group")
    save(fig, "chart-jumps.png")


# ---------------------------------------------------------------- 7 timeout
def timeout():
    tos = [55, 60, 75, 90, 120, 180]
    rs = [avg(**{**CASE, **FINAL, "timeout": t, "p_stall": .02}) for t in tos]
    RESULTS["timeout"] = [{"timeout": t, "p50": round(r["wait_p50"]), "p90": round(r["wait_p90"]), "evict": round(r["evict_per_day"], 1)} for t, r in zip(tos, rs)]
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(tos, [r["wait_p50"] for r in rs], "-o", color=C_ACC, lw=2.5, label="median wait")
    ax.plot(tos, [r["wait_p90"] for r in rs], "-o", color=C_P, lw=2.5, label="p90 wait")
    ax.axvspan(40, 57, color=C_BAD, alpha=.08); ax.text(41, max(r["wait_p90"] for r in rs) * .9, "evicts healthy\nslow builds", color=C_BAD, fontsize=9)
    ax.set_xlim(40, 185); ax.set_xlabel("Status check timeout (min)  ·  normal build p99 ≈ 57 min"); ax.set_ylabel("minutes")
    ax.set_title("Status check timeout with 2% of builds hanging"); ax.legend(frameon=False)
    save(fig, "chart-timeout.png")


# ---------------------------------------------------------------- 8 queue depth over a day + 9 gantt
def day_views():
    fig, ax = plt.subplots(figsize=(10, 4))
    for C, col, lab in ((12, C_WARN, "concurrency 12"), (24, C_OK, "concurrency 24 (Atlas)"), (8, C_BAD, "concurrency 8")):
        r = sim(**{**CASE, **FINAL, "C": C}, days=4, seed=7, trace=True)
        s = [p for p in r["series"] if 2 * 1440 <= p[0] < 3 * 1440]
        ax.plot([(p[0] - 2 * 1440) / 60 + 8 for p in s], [p[1] for p in s], color=col, lw=2, label=lab)
    ax.axvspan(8, 18, color=C_ACC, alpha=.05); ax.text(8.2, ax.get_ylim()[1] * .92, "PRs arrive 08:00–18:00 (15/h)", color=C_ACC, fontsize=9)
    ax.set_xlim(8, 32); ax.set_xticks(range(8, 33, 2), [f"{t%24:02d}:00" for t in range(8, 33, 2)], fontsize=9)
    ax.set_ylabel("PRs in the queue"); ax.set_title("Queue depth across one simulated day"); ax.legend(frameon=False)
    save(fig, "chart-queue-depth.png")

    r = sim(**{**CASE, **FINAL}, days=4, seed=13, trace=True)
    fails = [e for e in r["log"] if e["k"] == "fail" and 2 * 1440 + 60 < e["enq"] < 2 * 1440 + 420]
    t0 = (fails[0]["enq"] - 40) if fails else 2 * 1440 + 120; t1 = t0 + 150
    ev = [e for e in r["log"] if e["s"] < t1 and e["e"] > t0 - 60 and e["enq"] >= t0 - 30]
    prs = sorted({e["pr"] for e in ev}, key=lambda p: min(e["enq"] for e in ev if e["pr"] == p))[:34]
    fig, ax = plt.subplots(figsize=(11, 9))
    clock = lambda m: (m - 2 * 1440) / 60 + 8
    for i, p in enumerate(prs):
        es = [e for e in ev if e["pr"] == p]
        ax.plot([clock(es[0]["enq"])], [i], "o", color=HEX(FG), ms=4)
        for e in es:
            col = {"merged": C_OK, "discard": C_G, "fail": C_BAD}[e["k"]]
            ax.barh(i, (e["e"] - e["s"]) / 60, left=clock(e["s"]), color=col, height=.62)
            if e["k"] == "merged":
                if e["m"] - e["e"] > 0.5:
                    ax.barh(i, (e["m"] - e["e"]) / 60, left=clock(e["e"]), color=C_OK, alpha=.3, height=.62)
                ax.plot([clock(e["m"])], [i], "D", color=C_OK, ms=6, mec="white")
            if e["k"] == "fail":
                ax.text(clock(e["e"]) + .02, i + .25, "flaky" if e.get("flake") else "broken", fontsize=7, color=C_BAD)
    ax.set_yticks(range(len(prs)), [f"#{p}" for p in prs], fontsize=8); ax.invert_yaxis()
    ax.set_xlim(clock(t0 - 10), clock(t1 + 90))
    ticks = np.arange(np.ceil(clock(t0 - 10) * 4) / 4, clock(t1 + 90), .25)
    ax.set_xticks(ticks, [f"{int(t)%24:02d}:{int(round((t%1)*60)):02d}" for t in ticks], fontsize=8)
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    ax.legend(handles=[Line2D([], [], marker="o", ls="", color=HEX(FG), label="queued"), Patch(color=C_OK, label="merge-group CI (passed)"),
                       Patch(color=C_OK, alpha=.3, label="passed, waiting for batch"), Line2D([], [], marker="D", ls="", color=C_OK, label="landed on main"),
                       Patch(color=C_BAD, label="CI failed → evicted"), Patch(color=C_G, label="build discarded (rebuilt)")], loc="upper right", fontsize=8.5, ncol=2, framealpha=.95)
    ax.set_title("One slice of the simulation: 2.5 hours of Atlas's queue (concurrency 24, limits 3/8/10)")
    save(fig, "chart-gantt.png")


# ---------------------------------------------------------------- 10 failure position cost
def position_cost():
    N = 12
    fig, ax = plt.subplots(figsize=(9, 3.6))
    ks = np.arange(1, N + 1); cost = N - ks
    cols = [C_BAD if k == 1 else (C_WARN if k < N else C_OK) for k in ks]
    ax.bar(ks, cost, color=cols)
    for k, c in zip(ks, cost):
        ax.text(k, c + .2, str(c), ha="center", fontsize=9)
    ax.set_xticks(ks, [("1\nfirst" if k == 1 else (f"{k}\nlast" if k == N else str(k))) for k in ks])
    ax.set_xlabel("Position of the failing PR among 12 in-flight groups"); ax.set_ylabel("Builds discarded & rebuilt")
    ax.set_title("Where a failure happens decides what it costs"); ax.set_ylim(0, N + 1)
    save(fig, "chart-failure-position.png")


# ---------------------------------------------------------------- infographics
def kpis():
    before = avg(**{**CASE, "C": 5, "strict": True, "mn": 1, "mx": 5, "wait": 5, "timeout": 60})
    mid = avg(**{**CASE, "C": 12, "strict": True, "mn": 1, "mx": 5, "wait": 5, "timeout": 60})
    after = avg(**{**CASE, **FINAL})
    shift = avg(**{**CASE, **FINAL, "p_bad": .01, "p_flake": .01})
    RESULTS["phases"] = {k: {m: round(v[m], 2) for m in ("wait_p50", "wait_p90", "builds_per_pr", "wasted_pct", "deploys_per_day", "evict_per_day", "merged_per_day", "depth_max", "avg_batch")}
                         for k, v in (("day1", before), ("tuned12", mid), ("final", after), ("shiftleft", shift))}
    fig = plt.figure(figsize=(12, 3.4)); ax = fig.add_axes([0, 0, 1, 1]); ax.axis("off"); ax.set_xlim(0, 12); ax.set_ylim(0, 3.4)
    fmt = lambda m: f"{m/60:.1f} h" if m >= 90 else f"{m:.0f} min"
    cards = [("Median queue wait", fmt(before["wait_p50"]), fmt(after["wait_p50"]), C_ACC),
             ("p90 queue wait", fmt(before["wait_p90"]), fmt(after["wait_p90"]), C_P),
             ("PRs landed / day", f"{before['merged_per_day']:.0f}*", f"{after['merged_per_day']:.0f}", C_OK),
             ("Deploys to staging / day", f"{before['deploys_per_day']:.0f}", f"{after['deploys_per_day']:.0f}", C_T),
             ("Red-main incidents", "≈3/week†", "0", C_BAD)]
    for i, (t, a, b, c) in enumerate(cards):
        x = .15 + i * 2.37
        ax.add_patch(FancyBboxPatch((x, .3), 2.2, 2.8, boxstyle="round,pad=0.02,rounding_size=0.15", fc=HEX(CARD), ec=HEX(LINE)))
        ax.add_patch(plt.Rectangle((x, 3.0), 2.2, .1, color=c))
        ax.text(x + 1.1, 2.62, t, ha="center", fontsize=11, fontweight="bold", color=HEX(FG))
        ax.text(x + 1.1, 1.75, b, ha="center", fontsize=24, fontweight="bold", color=c)
        ax.text(x + 1.1, 1.05, f"day one: {a}", ha="center", fontsize=10, color=HEX(MUTED))
    ax.text(6, .08, "Atlas simulation, final configuration vs day-one configuration (concurrency 5). *Backlog never cleared. †Before the queue (\"just merge\").",
            ha="center", fontsize=8.5, color=HEX(MUTED))
    save(fig, "infographic-kpis.png")


def settings_matrix():
    rows = ["Build concurrency ↑", "Max merge size ↑", "Min merge size ↑", "Min-size wait time ↑", "Status check timeout ↑",
            "'Only merge non-failing' OFF", "Jump to top (each use)", "Merge method (history only)"]
    cols = ["Throughput", "Latency", "CI cost", "Blast radius\nper deploy", "Strictness /\nattribution"]
    M = [[+2, +2, -2, 0, 0], [+1, +1, 0, -2, 0], [0, -1, 0, -1, 0], [0, -1, 0, 0, 0], [0, -1, 0, 0, +1],
         [+1, +1, +1, 0, -2], [-1, -2, -2, 0, 0], [0, 0, 0, 0, 0]]
    notes = [["more groups in flight", "less slot waiting", "more runners & discards", "", ""],
             ["bigger batches", "passed PRs land sooner", "", "more PRs per deploy", ""],
             ["", "PRs wait for a batch", "", "fewer, larger deploys", ""],
             ["", "worst-case batch delay", "", "", ""],
             ["", "hung builds block longer", "", "", "fewer false timeouts"],
             ["flakes don't evict", "fewer rebuilds", "fewer rebuilds", "", "a failing PR can land"],
             ["", "all in-flight groups rebuild", "all in-flight CI wasted", "", ""],
             ["", "", "", "", ""]]
    cmap = {2: "#1a7f37", 1: "#4ac26b", 0: "#eaeef2", -1: "#f5a623", -2: "#cf222e"}
    fig, ax = plt.subplots(figsize=(12, 5.4)); ax.axis("off"); ax.set_xlim(0, 5 * 2.1 + 3.2); ax.set_ylim(0, len(rows) + 1.2)
    for j, c in enumerate(cols):
        ax.text(3.2 + j * 2.1 + 1.0, len(rows) + .55, c, ha="center", va="center", fontweight="bold", fontsize=10)
    for i, r in enumerate(rows):
        y = len(rows) - i - 1
        ax.text(0, y + .5, r, va="center", fontweight="bold", fontsize=10)
        for j in range(5):
            v = M[i][j]
            ax.add_patch(FancyBboxPatch((3.2 + j * 2.1, y + .08), 2.0, .84, boxstyle="round,pad=0,rounding_size=0.08", fc=cmap[v], ec="white"))
            sym = {2: "▲▲ better", 1: "▲ better", 0: "–", -1: "▼ worse", -2: "▼▼ worse"}[v]
            ax.text(3.2 + j * 2.1 + 1.0, y + .62, sym, ha="center", va="center", fontsize=9, fontweight="bold", color="white" if abs(v) == 2 else HEX(FG))
            ax.text(3.2 + j * 2.1 + 1.0, y + .3, notes[i][j], ha="center", va="center", fontsize=7, color="white" if abs(v) == 2 else HEX(MUTED))
    ax.set_title("What each merge queue setting does to the system", fontsize=14, fontweight="bold")
    save(fig, "infographic-settings-matrix.png")


if __name__ == "__main__":
    for f in (capacity, position_cost, settings_matrix, kpis, concurrency, heatmap, strictness, limits, jumps, timeout, day_views):
        print("…", f.__name__, flush=True); f()
    with open(os.path.join(ASSETS, "simulation-results.json"), "w") as fh:
        json.dump(RESULTS, fh, indent=1)
