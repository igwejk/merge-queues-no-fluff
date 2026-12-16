# GitHub Merge Queues, No Fluff

Two pull requests can pass CI separately and still break `main` together. GitHub's merge queue tests the combined changes before merging. If an earlier pull request leaves the queue, later builds may have to start over.

[Read the paper online](https://igwejk.github.io/merge-queues-no-fluff/) or [open the Markdown source](docs/index.md). The Mermaid diagrams are inline. The charts and animations are generated separately.

* [Configure CI](docs/index.md#6-wiring-ci-for-the-merge-queue) and [choose queue settings](docs/index.md#7-configuration-settings-reference).
* [Follow a queued pull request](docs/index.md#9-observability-seeing-the-queue-and-its-workflows) or [diagnose a stalled merge](docs/index.md#12-pitfalls-and-troubleshooting).
* [Compare the Atlas configurations](docs/index.md#8-case-study-the-atlas-monorepo). Atlas is a fictional monorepo with 15 arrivals per working hour and a typical 45-minute build. See the [model assumptions](docs/index.md#appendix-a-simulation-model) and [saved results](docs/assets/simulation-results.json).

## Repository layout

| Path | What it is |
|---|---|
| `docs/index.md` | The paper (Markdown + Mermaid) |
| `docs/assets/` | Simulation results and generated charts, infographics, animations and poster frames |
| [`tools/sim.py`](tools/sim.py) | Queue simulator, including retries, timeouts and batching |
| [`tools/charts.py`](tools/charts.py) | Atlas settings, simulation runs and plots |
| [`tools/gifs.py`](tools/gifs.py), [`tools/anim.py`](tools/anim.py) | Scripted scenarios and the renderer that turns them into GIFs |
| [`tools/build_assets.py`](tools/build_assets.py) | Regenerates the images and results in `docs/assets/` |
| [`mkdocs.yml`](mkdocs.yml) | Material for MkDocs configuration, including Mermaid support |
| [`.github/workflows/pages.yml`](.github/workflows/pages.yml) | Builds and deploys the paper to GitHub Pages |

## Build locally

Use Python 3.12 to match the Pages workflow. From the repository root in Bash or Zsh, create a virtual environment and install the dependencies:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Generate the figures before starting the preview. The generator also reruns the Atlas simulations and overwrites `docs/assets/simulation-results.json`.

```bash
python tools/build_assets.py
mkdocs serve
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). You can edit the paper without regenerating the figures. Stop the server with `Ctrl+C`. To build the static site in `site/` with warnings treated as errors, run `mkdocs build --strict`.

If `mkdocs` isn't found, reactivate the virtual environment in the current shell. If the paper loads but images are missing, check that the generator finished and wrote PNG and GIF files to `docs/assets/`. Running `mkdocs serve` alone doesn't create them.

## Publishing

In **Settings → Pages → Build and deployment**, set **Source** to **GitHub Actions**. A push to `main` or a manual run starts **Build and deploy paper**. The workflow generates the assets, builds the site with `mkdocs build --strict` and deploys it to GitHub Pages.

The workflow also tries to commit changed assets back to the repository. If branch protection blocks that push, deployment can still succeed. If figures appear on Pages but not in the Markdown on GitHub, check the **Commit generated assets** step.
