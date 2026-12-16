# GitHub Merge Queues, No Fluff

A technical paper for engineers, architects and engineering managers. It explains GitHub merge queues end to end: the problem they solve, how they compare with other merge strategies, the lifecycle of a queued pull request, every configuration setting, CI wiring, observability, stacked PRs, and a simulated case study of a busy monorepo (15 PRs/hour, 45-minute build).

* 📄 **Read it online:** https://igwejk.github.io/merge-queues-no-fluff/
* 📝 **Markdown source:** [`docs/index.md`](docs/index.md) (renders on GitHub, including Mermaid diagrams)

## Repository layout

| Path | What it is |
|---|---|
| `docs/index.md` | The paper (Markdown + Mermaid) |
| `docs/assets/` | Generated GIFs, charts and infographics, plus `simulation-results.json` |
| `tools/sim.py` | Discrete-event merge queue simulator behind the case study |
| `tools/anim.py`, `tools/gifs.py` | Storyboard → animated GIF engine and the storyboards |
| `tools/charts.py` | Simulation sweeps, charts and infographics |
| `tools/build_assets.py` | Regenerates everything in `docs/assets/` |
| `mkdocs.yml` | Site configuration (MkDocs Material) |
| `.github/workflows/pages.yml` | Builds assets + site and deploys to GitHub Pages on every push to `main` |

## Build locally

```bash
pip install -r requirements.txt
python tools/build_assets.py   # ~1 minute
mkdocs serve                    # http://127.0.0.1:8000
```

## Publishing

Pushing to `main` runs the **Build and deploy paper** workflow. It regenerates the assets, commits them back to `docs/assets/` (so the Markdown also renders on github.com), builds the site with `mkdocs build --strict`, and deploys it to GitHub Pages.

One-time setup: **Settings → Pages → Build and deployment → Source: GitHub Actions**.

The Atlas case study is fictional. Its numbers come from the simulator in `tools/sim.py`, and its assumptions are documented in Appendix A of the paper.
