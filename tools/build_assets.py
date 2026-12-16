"""Regenerate every figure, chart and GIF used by docs/index.md.

    python tools/build_assets.py

Outputs go to docs/assets/. Deterministic: fixed simulation seeds.
"""
import time
import gifs, charts

if __name__ == "__main__":
    t = time.time()
    print("Rendering animations…", flush=True)
    gifs.concepts(); gifs.case()
    print("Running simulations and drawing charts…", flush=True)
    for f in (charts.capacity, charts.position_cost, charts.settings_matrix, charts.kpis, charts.concurrency,
              charts.heatmap, charts.strictness, charts.limits, charts.jumps, charts.timeout, charts.day_views):
        print("  ·", f.__name__, flush=True); f()
    import json, os
    with open(os.path.join(charts.ASSETS, "simulation-results.json"), "w") as fh:
        json.dump(charts.RESULTS, fh, indent=1)
    print(f"Done in {time.time() - t:.0f}s")
