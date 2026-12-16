---
title: "GitHub Merge Queues, No Fluff - A Technical Paper"
description: "How GitHub merge queues work, how to configure them, and what they do to a busy monorepo, illustrated with a simulated case study."
---

# GitHub Merge Queues, No Fluff

**A technical paper for engineers, architects and engineering managers**

*Version 1.0 · December 2026 · All diagrams, charts and animations in this paper are generated from code in [`tools/`](https://github.com/igwejk/merge-queues-no-fluff/tree/main/tools) and can be regenerated with `python tools/build_assets.py`.*

---

## Abstract

On a busy branch, a pull request (PR) that passed CI was tested against a version of `main` that no longer exists. Two green PRs can therefore merge cleanly and still break the build. GitHub's **merge queue** closes this gap. It tests every PR on top of the latest base branch *plus every PR queued ahead of it*, runs those tests in parallel, and merges only combinations that passed.

This paper explains the problem, compares the merge queue with the alternatives, and walks through the life of a queued PR in detail. It then explains every configuration setting and quantifies each one using a simulated case study: **Atlas**, a monorepo that receives **15 PRs per hour** and has a **45-minute, 16-shard build**. The case study covers the happy path, CI failures at the first, middle and last queue positions, flaky tests, timeouts, stacked PRs and jumping the queue. Each scenario has an animation.

**Key findings from the Atlas simulation:**

![Atlas: final configuration vs day-one configuration](assets/infographic-kpis.png)

1. **Build concurrency must exceed _arrival rate × CI duration × builds per PR_.** For Atlas that's 15/h × 0.75 h × 1.68 ≈ 19. Atlas's day-one setting of 5 produced a backlog that never cleared (median wait 27.8 h). The final setting of 24 brings the median wait to 66 min.
2. **Your queue failure rate matters more than any setting.** At concurrency 24, going from 3% broken + 2% flaky to 1% + 1% cuts CI builds per merged PR from 1.68 to 1.21 (about 28% fewer runner-hours) and the p90 wait from 139 to 95 min.
3. **A failure's cost depends on its position.** A failure at the head of the queue discards every build behind it. A failure at the tail discards nothing.
4. **Merge limits are a deployment control, not a CI control.** Atlas cut merges (and staging deploys) to `main` from 148 to 43 per day, with no change to median latency.
5. **"Only merge non-failing PRs" OFF** absorbs flaky tests (median wait 70 min instead of 198 min at a 6% flake rate). It costs a little when tests are not flaky, and it gives up strict per-PR attribution.
6. **Jumping the queue is expensive.** If 2% of PRs jump, the median wait goes from 66 to 108 min.

> **Reading guide.**
> **Engineers:** §3–§6 (how it works and how to wire CI) and §9 (observability).
> **Architects:** §2, §7 (settings) and §8 (case study and capacity model).
> **Engineering managers:** the Abstract, §8.1–§8.3, §11 (rollout) and §12 (pitfalls).

### Contents

1. [The problem: stale validation](#1-the-problem-stale-validation)
2. [Ways to merge into a busy branch](#2-ways-to-merge-into-a-busy-branch)
3. [Core concepts and vocabulary](#3-core-concepts-and-vocabulary)
4. [Lifecycle of a pull request in the queue](#4-lifecycle-of-a-pull-request-in-the-queue)
5. [Speculative merge groups, concurrency and multiple queues](#5-speculative-merge-groups-concurrency-and-multiple-queues)
6. [Wiring CI for the merge queue](#6-wiring-ci-for-the-merge-queue)
7. [Configuration settings reference](#7-configuration-settings-reference)
8. [Case study: the Atlas monorepo](#8-case-study-the-atlas-monorepo)
9. [Observability: seeing the queue and its workflows](#9-observability-seeing-the-queue-and-its-workflows)
10. [Stacked pull requests and the merge queue](#10-stacked-pull-requests-and-the-merge-queue)
11. [Rollout playbook](#11-rollout-playbook)
12. [Pitfalls and troubleshooting](#12-pitfalls-and-troubleshooting)
13. [FAQ: resolving the usual ambiguities](#13-faq-resolving-the-usual-ambiguities)
14. [References](#14-references)
15. [Appendix A: simulation model](#appendix-a-simulation-model)

---

## 1. The problem: stale validation

PR checks run against the base branch **as it was** when the PR was last updated. On a busy branch, that snapshot is out of date within minutes. Git only detects *textual* conflicts, so two changes to different lines merge cleanly even when the result can't compile. This is a **semantic conflict**.

```mermaid
gitGraph
  commit id: "C0"
  branch pr-A
  checkout pr-A
  commit id: "A: rename calculateFee to computeFee"
  checkout main
  branch pr-B
  checkout pr-B
  commit id: "B: add new call to calculateFee"
  checkout main
  merge pr-A id: "A lands - CI was green vs C0"
  merge pr-B id: "B lands - main is now broken" type: HIGHLIGHT
```

PR A was tested against `C0`, and so was PR B. **Nobody ever tested `C0 + A + B`.** The first build of that combination happens on `main`, and every developer who branches from it inherits the breakage.

The exposure grows with traffic. With an arrival rate λ and a CI duration *T*, about **λ × T** PRs land during one PR's CI run. For Atlas that's 15/h × 0.75 h ≈ **11 PRs** that each green PR was never tested against.

---

## 2. Ways to merge into a busy branch

| Strategy | How it works | Safety | Throughput | Developer effort | Typical failure mode |
|---|---|---|---|---|---|
| **Just merge** | Merge as soon as the PR's own checks are green | ✘ Semantic conflicts reach `main` | Unlimited | None | Red `main`, revert scramble, blocked deploys |
| **Require branches to be up to date** | Branch protection forces each PR to include the latest `main` and re-run CI before merging | ✔ | **Serial**: at most 1 merge per (CI + reaction time) | High: "Update branch" treadmill | PRs race each other, and most CI runs test branches that then lose the race |
| **Post-merge CI with auto-revert** | Merge freely, test `main`, revert offenders | Partial: `main` is red until the revert | High | Low | Broken window, noisy history, flaky reverts |
| **External batching bots** | A bot batches PRs, tests them, and bisects failures | ✔ | High | Low | Another system to run and secure |
| **GitHub merge queue** | GitHub tests each PR on top of the PRs ahead of it, in parallel, and merges only what passed | ✔ | **Parallel**: up to *concurrency ÷ CI time* | Low: click "Merge when ready" | Wasted CI when entries fail, so you need to tune it |

The merge queue gives the same guarantee as *Require branches to be up to date*. The difference is that the *queue* keeps branches up to date and re-tests them, not the author. GitHub's documentation puts it this way: the queue provides the same benefits as that rule "but does not require a pull request author to update their pull request branch and wait for status checks to finish before trying to merge."

![Capacity of serial up-to-date merging vs a merge queue](assets/chart-capacity.png)

For Atlas, serial "up to date" merging can land **about 1 PR per hour** (45-min CI + about 15 min for the author to react). Demand is 15 per hour, so it can't keep up at any setting. A merge queue's ceiling is `concurrency × 60 / T`, which is 32 per hour at concurrency 24, minus whatever failures waste.

---

## 3. Core concepts and vocabulary

| Term | Meaning |
|---|---|
| **Merge queue** | An ordered (FIFO) list of PRs waiting to merge into **one** protected branch. Each branch that requires a queue has its own queue. |
| **Queue entry** | A PR's place in the queue. A PR is either in its queue exactly once or not at all. |
| **Merge group** | The combination under test for an entry: *latest base branch + every entry ahead + this entry*. |
| **Temporary branch** | Where a merge group lives: `gh-readonly-queue/<base>/pr-<N>-<sha>`. It has a **different SHA** from the PR head. |
| **`merge_group` event** | The webhook / Actions event (`checks_requested`) that tells CI to test a merge group. It's separate from `pull_request` and `push`. |
| **Required checks** | The same status checks gate both *entering* the queue (on the PR) and *leaving* it (on the merge group). |
| **Build concurrency** | The maximum number of merge groups that have been dispatched to CI at the same time (1–100). |
| **Merge limits** | The minimum and maximum number of PRs merged into the base at once, and how long to wait to reach the minimum. |
| **Eviction (dequeue)** | Removing an entry because of a failure, timeout, conflict, protection failure or a manual request. |
| **Invalidation** | Discarding the merge groups *behind* an evicted or reordered entry and rebuilding them. |

```mermaid
flowchart LR
  subgraph Dev["Developers"]
    D1[Author] -->|push| PR[Pull request]
    R[Reviewer] -->|approve| PR
  end
  PR -->|pull_request checks| CI1[(CI)]
  CI1 -->|required checks ✔| PR
  PR -->|Merge when ready| Q{{Merge queue for main}}
  Q -->|creates| TB["gh-readonly-queue/main/pr-N-sha<br/>(base + PRs ahead + this PR)"]
  TB -->|merge_group: checks_requested| CI2[(CI)]
  CI2 -->|required checks on group SHA| Q
  Q -->|fast-forward tested commit| M[(main)]
  M -->|push| DEP[Deploy pipeline]
  BP[Branch protection / ruleset<br/>Require merge queue + settings] -.configures.-> Q
```

**Availability.** Merge queues are available in public repositories owned by organizations, and in private repositories of organizations on GitHub Enterprise Cloud. They are also available in organization-owned repositories on GitHub Enterprise Server. Repository admins configure them, and users with write access add PRs to the queue.

---

## 4. Lifecycle of a pull request in the queue

### 4.1 States

```mermaid
stateDiagram-v2
  [*] --> Open: PR opened
  Open --> Ready: reviews ✔ + PR required checks ✔
  Open --> AutoMergePending: "Merge when ready" clicked early
  AutoMergePending --> Queued: requirements met
  Ready --> Queued: "Merge when ready" / gh pr merge / enqueuePullRequest
  Queued --> AwaitingSlot: build concurrency reached
  AwaitingSlot --> AwaitingChecks: slot frees, merge_group dispatched
  Queued --> AwaitingChecks: merge_group dispatched
  AwaitingChecks --> Mergeable: required checks ✔ on group
  Mergeable --> WaitingForBatch: fewer than min merge size
  WaitingForBatch --> Merged: min reached or wait time expired
  Mergeable --> Merged: batch formed
  AwaitingChecks --> Removed: check ✘ / timeout / conflict / protection failure
  Queued --> Removed: "Remove from queue" / dequeuePullRequest
  AwaitingChecks --> AwaitingChecks: entry ahead removed or jump → group rebuilt
  Removed --> Open: author fixes and re-queues (back of the queue)
  Merged --> [*]
```

> **Note:** in the GraphQL API, `MergeQueueEntry.state` exposes a coarser set of states (`QUEUED`, `AWAITING_CHECKS`, `MERGEABLE`, `UNMERGEABLE`, `LOCKED`). The diagram above is a conceptual model that also shows the batching and slot waits.

### 4.2 The sequence, end to end

```mermaid
sequenceDiagram
  autonumber
  actor A as Author
  participant PR as Pull request
  participant Q as Merge queue (main)
  participant CI as CI (Actions / Jenkins / …)
  participant M as main
  A->>PR: push, request review
  PR->>CI: pull_request event
  CI-->>PR: required checks ✔
  A->>Q: Merge when ready
  Q->>Q: create gh-readonly-queue/main/pr-42-{sha}<br/>= main + entries ahead + #42
  Q->>CI: merge_group (checks_requested)
  CI-->>Q: required checks on group SHA
  alt all required checks pass (and entries ahead merged)
    Q->>M: merge tested commit (merge / squash / rebase)
    Q-->>PR: merged, pull_request.dequeued
  else failure / timeout / conflict
    Q-->>PR: removed, reason on timeline
    Q->>Q: rebuild every group behind #42 without it
  end
```

### 4.3 Step by step

1. **Get the PR ready.** It must meet the branch's protection rules, such as reviews, CODEOWNERS and the required `pull_request` checks.
2. **Enqueue it.** Click **Merge when ready**, then **Confirm merge when ready**, or run `gh pr merge`. If the requirements aren't met yet, GitHub turns on auto-merge and queues the PR once they are, even if *Allow auto-merge* is disabled. To enqueue *only if possible right now*, use the GraphQL mutation `enqueuePullRequest`, which returns an error that explains why if it can't.
3. **The merge group is built.** GitHub creates the temporary branch containing the latest base, the entries ahead, and this PR.
4. **CI is triggered.** A `merge_group` (`checks_requested`) event is dispatched if a concurrency slot is free. Otherwise the entry waits for a slot.
5. **Merge or evict.** When the required checks pass and the entries ahead are resolved, the tested commit lands using the queue's merge method, subject to merge limits. On failure, timeout, conflict or a protection failure, the PR is removed, the reason is posted on its timeline, and the groups behind it are rebuilt.

The animation below shows the basic mechanics.

![How a merge queue operates](assets/concept-01-queue-operates.gif)

**The key property:** what lands on `main` is *exactly* the commit CI tested. Nothing is re-merged afterwards, so there's no gap between "tested" and "shipped".

---

## 5. Speculative merge groups, concurrency and multiple queues

### 5.1 Speculation

The queue doesn't wait for entry 1 to finish before testing entry 2. It **assumes** the entries ahead will pass and tests entry *k* as `base + 1 + … + k`, all in parallel. If they all pass, each lands without a rebuild. If one fails, its group and every group behind it are invalid. The failing entry is evicted, and the queue rebuilds everything behind it.

| Queue position | Merge group tested | If it passes |
|---|---|---|
| 1 — PR #1 | `main + #1` | #1 lands |
| 2 — PR #2 | `main + #1 + #2` | #2 lands with no rebuild, because it already tested the new `main` + #2 |
| 3 — PR #3 | `main + #1 + #2 + #3` | #3 lands |

### 5.2 "Concurrent queues" means two different things

* **Concurrency inside one queue** is the *Build concurrency* setting. It's the number of merge groups dispatched to CI at once. Entries beyond the limit keep their position but get no `merge_group` event until a slot frees up. It changes speed and cost, **never** order or correctness.

![Build concurrency inside one queue](assets/concept-02-build-concurrency.gif)

* **Multiple queues** exist because every protected branch that requires a merge queue (`main`, `release/2.0`, …) has its **own** queue, settings, slots and order. Queues don't block each other; they only compete for runners.

![Several queues, one PR per queue](assets/concept-03-multiple-queues.gif)

**Can one PR be in several queues?** No. A PR has exactly one base branch, so it has exactly one queue, and it can't be in that queue twice. To ship a change to another branch, open another PR (a cherry-pick or backport). What *does* happen is that a queued PR's **changes** are included in every merge group behind it. That's why its failure invalidates all of them.

---

## 6. Wiring CI for the merge queue

### 6.1 The rule

The queue waits for **the same required checks** to report on the **merge group's SHA**. GitHub Actions runs a workflow on a merge group only if that workflow listens for `merge_group`. Third-party CI must build pushes to branches starting with `gh-readonly-queue/<base>`.

```mermaid
flowchart LR
  subgraph Events
    E1[pull_request] --> J
    E2[merge_group<br/>checks_requested] --> J
  end
  J["Workflow 'ci'<br/>job: gate (required)"] --> S1[Status on PR head SHA<br/>gates ENTRY to the queue]
  J --> S2[Status on merge-group SHA<br/>gates EXIT from the queue]
  T3[3rd-party CI] -->|builds gh-readonly-queue/main/*| S2
```

### 6.2 Recommended workflow (fast on PRs, full in the queue)

```yaml
name: ci
on:
  pull_request:
    branches: [main]
  merge_group:
    types: [checks_requested]   # the only activity type today
    branches: [main]            # filters on the TARGET branch of the group

concurrency:
  # Every merge group has a unique ref, so groups never cancel each other.
  group: ci-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: make build lint unit-test

  integration:
    # Full 16-shard suite: in the queue only (PRs get the fast checks above)
    if: github.event_name == 'merge_group'
    runs-on: ubuntu-latest
    strategy: { matrix: { shard: [1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16] } }
    steps:
      - uses: actions/checkout@v4
      - run: make integration-test SHARD=${{ matrix.shard }}

  gate:                      # <- the ONLY required status check
    if: always()
    needs: [build, integration]
    runs-on: ubuntu-latest
    steps:
      - name: Fail if any needed job failed or was cancelled
        if: contains(needs.*.result, 'failure') || contains(needs.*.result, 'cancelled')
        run: exit 1
      - run: echo "all required work passed"
```

**Why both triggers?** The same required check gates entry to the queue. If it only ran on `merge_group`, it would never report on the PR, and the PR could never enter the queue. Keep the PR run light and put the expensive suite on `merge_group`.

> **Watch out:** a **skipped** job reports **Success**. Here `integration` is skipped on PRs by design. Make sure no job that *must* run in the queue is accidentally skipped there, for example by an `if:` that reads `github.event.pull_request.*`, which is empty in `merge_group` runs.

### 6.3 Merge-group context

| Variable | Value in a `merge_group` run |
|---|---|
| `GITHUB_REF` | `refs/heads/gh-readonly-queue/main/pr-42-<sha>` |
| `GITHUB_SHA` | SHA of the merge group commit |
| `github.event.merge_group.base_sha` / `head_sha` | Base and head of the group. Use these for change detection instead of `pull_request.base.sha` |
| `github.event.pull_request` | **Empty.** Scripts that expect a PR number fail. |

**Path filters:** the workflow syntax documents `paths` / `paths-ignore` for `push` and `pull_request`, not for `merge_group`. Required checks must **always report**, so use a gate job instead of path-filtered required workflows.

---

## 7. Configuration settings reference

Turn on **Require merge queue** in a branch protection rule or ruleset for the base branch. A branch protection rule whose pattern contains a wildcard (`*`) can't use a merge queue.

| Setting | Range | What it does | Ruleset API parameter |
|---|---|---|---|
| **Merge method** | merge · rebase · squash | How queued PRs land. Chosen by the queue, not per PR | `merge_method` |
| **Build concurrency** | 1–100 | Maximum number of `merge_group` webhooks dispatched at once, which throttles concurrent CI builds | `max_entries_to_build` |
| **Only merge non-failing pull requests** | on / off | **On:** every PR must pass its own group. **Off:** a PR whose group failed can still merge if the *last* PR in the group passed (the combined changes are proven) | `grouping_strategy` (`ALLGREEN` = on, `HEADGREEN` = off) |
| **Status check timeout** | minutes (API max 360) | How long to wait for CI before treating the checks as failed | `check_response_timeout_minutes` |
| **Merge limits: maximum** | 1–100 | The most PRs merged into the base in one operation | `max_entries_to_merge` |
| **Merge limits: minimum** | 1–100 | The fewest PRs to merge at once… | `min_entries_to_merge` |
| **Merge limits: wait time** | minutes | …unless this much time passes, after which a smaller group merges | `min_entries_to_merge_wait_minutes` |

> **Note:** merge limits **don't combine builds**. Each entry still gets its own merge group. Limits only decide *how many passed entries are merged to the base at once*. If merges to `main` trigger deploys, merge limits control your **deploy frequency and blast radius**.

![What each setting does to the system](assets/infographic-settings-matrix.png)

A ruleset expressing Atlas's final configuration (§8.2):

```json
{
  "name": "main: merge queue",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["refs/heads/main"], "exclude": [] } },
  "rules": [
    { "type": "merge_queue",
      "parameters": {
        "merge_method": "SQUASH",
        "max_entries_to_build": 24,
        "grouping_strategy": "HEADGREEN",
        "check_response_timeout_minutes": 60,
        "max_entries_to_merge": 8,
        "min_entries_to_merge": 3,
        "min_entries_to_merge_wait_minutes": 10 } },
    { "type": "required_status_checks",
      "parameters": { "strict_required_status_checks_policy": false,
                      "required_status_checks": [ { "context": "gate" } ] } }
  ]
}
```

### How to choose values

```mermaid
flowchart TD
  A[Measure λ = PRs/hour at peak<br/>T = merge-group CI p50, p99<br/>f = queue failure rate] --> B["Build concurrency ≥ λ × T × builds-per-PR<br/>(start with builds-per-PR ≈ 1 + 10·f), then add 20–30% headroom"]
  B --> C{Runner budget allows it?}
  C -- no --> D[Cut T: shard, cache, move slow suites<br/>Cut f: shift integration tests left]
  D --> B
  C -- yes --> E[Status check timeout = p99 of T + margin]
  E --> F{Flaky rate per build > ~2%?}
  F -- yes --> G[Only merge non-failing: OFF<br/>and quarantine flaky tests]
  F -- no --> H[Only merge non-failing: ON]
  G --> I{Does each merge to main deploy?}
  H --> I
  I -- yes --> J[Max = largest batch you can safely deploy and roll back<br/>Min 2–3, wait ≈ 20% of T]
  I -- no --> K[Min 1, max 5–10, wait 0–5]
```

---

## 8. Case study: the Atlas monorepo

> **Illustrative scenario.** "Atlas" is fictional. The team size, CI timings and failure rates are assumptions chosen to be realistic for a large monorepo. All numbers come from the discrete-event simulator in [`tools/sim.py`](https://github.com/igwejk/merge-queues-no-fluff/blob/main/tools/sim.py) (Appendix A), averaged over 3 seeds × 15 simulated days. Expect ±5–10% noise between configurations.

### 8.1 The setting

| Parameter | Value |
|---|---|
| Repository | Monorepo, ~300 engineers in two overlapping time zones |
| Arrival rate | **15 PRs/hour** (Poisson), 08:00–18:00, so about 150 PRs/day |
| PR checks (`pull_request`) | Build, lint, unit tests: ~15 min |
| Merge-group CI (`merge_group`) | **45 min p50 (σ 5 min, p99 ≈ 57 min)**: full build + 16-shard integration suite ≈ 720 runner-minutes per build |
| Queue failure profile | **3%** of PRs genuinely break when combined (semantic conflicts, integration regressions); **2%** of builds hit a flaky test |
| Deploys | Every merge to `main` triggers a 20-min staging deploy |

**Capacity model (Little's law).** Builds in flight needed = λ × T × (builds per merged PR) = 15/h × 0.75 h × 1.68 ≈ **19**. Build concurrency below about 11 can never keep up, even with zero failures.

### 8.2 Configuration journey

| Setting | Day one | Week two | **Final** | Why the final value |
|---|---|---|---|---|
| Merge method | Squash | Squash | **Squash** | One commit per PR on `main`; easy to revert and bisect |
| Build concurrency | 5 | 12 | **24** | ≈ 19 needed + ~25% headroom; ~79% slot utilisation |
| Only merge non-failing PRs | On | On | **Off** | 2% flaky builds; OFF absorbs them (§8.6) |
| Status check timeout | 60 min | 60 min | **60 min** | Just above the p99 build time (57 min) |
| Merge limits (min / max / wait) | 1 / 5 / 5 | 1 / 5 / 5 | **3 / 8 / 10 min** | Fewer, slightly larger staging deploys; small latency cost |

| Outcome (simulated) | Day one | Week two | **Final** | Final + shift-left (1% + 1%) |
|---|---|---|---|---|
| Median wait (enqueue → merged) | 27.8 h (backlog never clears) | 132 min | **66 min** | 52 min |
| p90 wait | 44.8 h | 290 min | **139 min** | 95 min |
| CI builds per merged PR | 1.30 | 1.71 | **1.68** | 1.21 |
| Share of CI minutes wasted | 15% | 29% | **33%** | 13% |
| PRs evicted per day | 7.5 | 7.7 | **4.6** | 1.6 |
| Merges (= deploys) to `main` per day | 96 | 68 | **43** | 47 |
| Peak queue depth | 335 | 87 | **63** | 49 |

Day one had too little concurrency: 5 slots × 60 / 45 ≈ 6.7 builds per hour against 15 arrivals. Week two worked but was slow. The final configuration halved wait times again. The biggest remaining lever wasn't a setting. Atlas moved its most failure-prone integration tests into the PR checks and quarantined flaky tests (the "shift-left" column), which saved **28% of merge-queue runner-hours** (≈ 3,050 → 2,200 runner-hours per day).

![Queue depth across a day](assets/chart-queue-depth.png)

![Wait and cost vs build concurrency](assets/chart-concurrency.png)

![Failure rate vs concurrency](assets/chart-heatmap.png)

Beyond about 24 slots, extra concurrency buys little: the median only drops from 66 to 57 min at 40 slots. Reducing failures moves every row of the heatmap.

### 8.3 What a morning looks like

Below is one 2.5-hour slice of the simulation. Most PRs merge 45–60 minutes after being queued. Then a genuinely broken PR (`#336`) shows what a failure near the head costs. Its group fails at about 10:33. Atlas runs with *Only merge non-failing* OFF, so the queue first waits to see whether a later group containing `#336` passes. They all fail, so `#336` is evicted at about 11:10. Every build behind it turns grey (discarded) and restarts. A second broken PR (`#338`) in the rebuilt queue repeats the cycle.

![2.5 hours of Atlas's queue](assets/chart-gantt.png)

The scenarios below zoom in on six queued PRs, `#201`–`#206`, with Atlas's final configuration.

### 8.4 Happy path

![Happy path with merge limits](assets/case-01-happy-path.gif)

* All six groups are dispatched immediately, because 6 < 24 slots.
* `#201` passes first but **waits for a batch** (minimum 3). `#202` and `#203` pass a few minutes later, and all three land in **one** push and **one** deploy.
* `#204`–`#206` form batch 2. **Six PRs in about 50 minutes, with 6 builds, 2 deploys, 0 rebuilds and 0 red-main minutes.**

### 8.5 When CI fails: first, middle or last

![Where a failure happens decides what it costs](assets/chart-failure-position.png)

**First PR fails.** Everything behind it contained `#201`, so all 5 in-flight builds are discarded and rebuilt without it. Everyone behind loses about one CI cycle (≈ 45 min). This is the most expensive position.

![First PR fails](assets/case-02-first-fails.gif)

**Middle PR fails.** Entries *ahead* (`#201`, `#202`) are unaffected and land. Here they land as a batch of 2 when the 10-minute wait expires. Entries *behind* (`#204`–`#206`) are rebuilt without `#203`.

![Middle PR fails](assets/case-03-middle-fails.gif)

**Last PR fails.** Nothing is behind it, so nothing is rebuilt. The only side effect is batching: `#204` and `#205` wait for the 10-minute timer because they can't reach the minimum of 3.

![Last PR fails](assets/case-04-last-fails.gif)

| Position of failure | Builds discarded (of *N* in flight) | Who is delayed | Lesson |
|---|---|---|---|
| First | *N* − 1 | Everyone | Keep the queue's failure rate low. Catch obvious failures in PR checks. |
| Middle (*k*) | *N* − *k* | Entries behind *k* | Ahead of the failure nothing changes. Behind it, one CI cycle is lost. |
| Last | 0 | Nobody (except batching) | Cheap, but it can hold the batch timer |

In every case the failing PR **never reaches `main`**. It's removed, the reason is posted on its timeline, and it goes to the **back** of the queue when its author re-queues it.

```mermaid
flowchart TD
  F[Group for entry k reports ✘] --> H{All entries ahead resolved?}
  H -- no --> W[Wait: ahead entries may be the real cause]
  W --> H
  H -- yes --> S{Only merge non-failing PRs?}
  S -- ON --> E[Evict entry k]
  S -- OFF --> L{"A later group (within max merge size) that contains k passes?"}
  L -- yes --> MG[Merge k together with that group]
  L -- "no / no later group" --> E
  E --> R[Invalidate & rebuild every group behind k]
  R --> N[Post reason on PR timeline · pull_request.dequeued · merge_group.destroyed]
```

> The "wait for entries ahead" and the "within max merge size" scope are modelling assumptions in our simulator. GitHub documents the outcomes (eviction, rebuilds, the OFF rule), not its internal scheduling.

### 8.6 Flaky tests and "Only merge non-failing pull requests"

![Flaky test with the setting OFF](assets/case-05-flaky-non-failing-off.gif)

![ON vs OFF across flake rates](assets/chart-non-failing.png)

| Flaky rate per build | Median wait, ON | Median wait, OFF | Evictions/day, ON | Evictions/day, OFF |
|---|---|---|---|---|
| 0% | 56 min | 65 min | 4.4 | 4.5 |
| 2% (Atlas) | 73 min | 66 min | 7.6 | 4.6 |
| 6% | 198 min | 70 min | 14.7 | 5.1 |

With no flaky tests, ON is slightly faster, because OFF waits for later groups before giving up on a genuinely broken PR. As flakiness rises, ON degrades sharply while OFF stays flat. **The trade-off with OFF:** a PR whose own group failed can land, so `main` may contain an individual commit that doesn't pass on its own, even though the combined result passed. That matters if you rely on per-commit bisecting or deploy individual commits.

### 8.7 Status check timeout and hung builds

![Timeout scenario](assets/case-07-timeout.gif)

![Timeout vs hung builds](assets/chart-timeout.png)

The queue can't tell a slow build from a hung one; it only sees "no result yet". With 2% of builds hanging, a 60-minute timeout gives a median wait of 72 min. A 180-minute timeout gives 140 min, because every hang blocks everything behind it for longer. Set the timeout **just above the p99 build time**. If it's lower, healthy slow builds get evicted. Atlas avoids that cost with OFF, but with ON each one would be an eviction.

### 8.8 Jumping the queue

![Jumping the queue](assets/case-06-jump-the-queue.gif)

A jumped PR goes **ahead of every entry**, so every in-flight group has the wrong base and must be rebuilt. GitHub warns that this "will cause a full rebuild of all in-progress pull requests". Since the merge queue became generally available, jumping on GitHub Enterprise is limited to admins by default, and the permission can be granted through a custom repository role.

![Cost of jumping](assets/chart-jumps.png)

| Share of PRs that jump | Median wait | p90 wait | Builds per merged PR |
|---|---|---|---|
| 0% | 66 min | 139 min | 1.68 |
| 1% | 78 min | 182 min | 1.93 |
| 2% | 108 min | 215 min | 2.39 |
| 5% | 132 min | 287 min | 2.86 |
| 10% | 227 min | 410 min | 3.94 |

**Atlas's policy:** jumping is allowed for SEV-1/SEV-2 incidents only, by the incident commander. Everything else, including "urgent" features, waits its turn.

### 8.9 Merge limits and deploys

![Merge limits vs deploys](assets/chart-merge-limits.png)

| Min / Max / Wait | Merges (deploys) per day | Avg PRs per merge | Median wait |
|---|---|---|---|
| 1 / 1 / 0 | 148 | 1.0 | 73 min |
| 1 / 8 / 0 | 63 | 2.4 | 59 min |
| 2 / 8 / 10 | 49 | 3.1 | 66 min |
| **3 / 8 / 10 (Atlas)** | **43** | **3.5** | **66 min** |
| 5 / 8 / 30 | 30 | 5.0 | 83 min |

Merge limits don't save CI, because each entry still gets its own build. What they control is **how many PRs ship to `main` (and to your deploy pipeline) at once**. Atlas chose min 3 / max 8 / wait 10 min. That's 55% fewer staging deploys than day one with no change to median latency, and the 10-minute wait caps how long a lonely passed PR can be held. Raising the wait to 30 min starts to cost latency.

### 8.10 Where Atlas's merge-queue CI time goes

```mermaid
pie showData
  title Merge-group CI minutes (final config)
  "Builds that landed" : 67
  "Discarded or failed builds" : 33
```

---

## 9. Observability: seeing the queue and its workflows

```mermaid
flowchart LR
  U[You] --> B[Repository → Branches page<br/>queue badge on the protected branch]
  U --> P[PR timeline → merge queue link<br/>queue view highlights your PRs]
  U --> A["Actions tab → filter event:merge_group<br/>runs on gh-readonly-queue/main/*"]
  U --> C["gh CLI: gh run list --event merge_group"]
  U --> G[GraphQL: repository.mergeQueue / PR.mergeQueueEntry]
  U --> W["Webhooks: merge_group (checks_requested, destroyed)<br/>pull_request (enqueued, dequeued)"]
```

| Question | Where to look |
|---|---|
| What's in the queue right now, and where's my PR? | **Branches** page for the repository, or the merge queue link at the bottom of the PR timeline. The queue view marks your own PRs. |
| Which CI runs belong to the queue? | **Actions** tab, filtered with `event:merge_group`. Runs show the `gh-readonly-queue/main/pr-…` ref. Each run is one merge group. |
| Why was my PR removed? | The PR **timeline** records the reason: failing check, timeout, conflict or manual removal. |
| What did the group contain? | The merge group's commit, and `merge_group.base_sha` / `head_sha` in the run's event payload. |
| How long until it merges? | GraphQL `PullRequest.mergeQueueEntry.estimatedTimeToMerge` (seconds) |

**CLI**

```bash
# Queue-triggered runs, newest first
gh run list --repo OWNER/REPO --event merge_group --limit 20
# Follow one run, or print only failed logs
gh run watch <run-id> --repo OWNER/REPO
gh run view <run-id> --repo OWNER/REPO --log-failed
# Add to the queue (enables auto-merge if checks are still running)
gh pr merge 42 --repo OWNER/REPO
```

Removing a PR from the queue and viewing the queue itself aren't available in GitHub CLI. Use the web UI or the GraphQL API.

**GraphQL**

```graphql
query QueueStatus {
  repository(owner: "OWNER", name: "REPO") {
    mergeQueue(branch: "main") {
      url
      nextEntryEstimatedTimeToMerge
      configuration {
        mergeMethod maximumEntriesToBuild maximumEntriesToMerge
        minimumEntriesToMerge minimumEntriesToMergeWaitTime
        checkResponseTimeout mergingStrategy
      }
      entries(first: 50) {
        nodes {
          position state enqueuedAt estimatedTimeToMerge jump solo
          pullRequest { number title author { login } }
          headCommit { oid }
        }
      }
    }
  }
}
```

The `enqueuePullRequest` and `dequeuePullRequest` mutations add and remove entries.

**Webhooks for dashboards**

| Event | Action | Use it to… |
|---|---|---|
| `merge_group` | `checks_requested` | Start CI, and count builds dispatched |
| `merge_group` | `destroyed` (reason `merged`, `invalidated`, `dequeued`) | Measure wasted builds: `invalidated` is a rebuild caused by an entry ahead |
| `pull_request` | `enqueued` / `dequeued` | Measure time in queue and eviction rate |

**Metrics to track:** p50/p90 time in queue · evictions per day by reason · builds per merged PR · share of `destroyed: invalidated` · queue depth at peak · flaky-failure rate on `merge_group` runs · jumps per week.

---

## 10. Stacked pull requests and the merge queue

A **stack** is a chain of PRs where each targets the branch of the one below, and the bottom PR targets the trunk (for example `main`). GitHub's stacked PRs are in **public preview** and subject to change. Their documentation says:

* **Stacks fully support merge queues.** All PRs in the stack are added to the queue in the correct order.
* **They fail together upwards.** If a PR is removed or ejected from the queue, every PR *above* it in the stack is removed too.
* **They're kept together.** The queue may let a merge group exceed its maximum size by up to 50% to keep a stack together. A larger stack is split across consecutive groups.
* **Each layer is held to the trunk's rules.** Required reviews, checks and CODEOWNERS are evaluated against the stack base, and `pull_request` workflows targeting `main` run for every layer.
* **Auto-merge isn't supported for stacked PRs**, so queue a stack once every layer is ready.

![A stack in the queue](assets/case-08-stacked-prs.gif)

**"What if #2 is a fix for #1?"**

| Setup | Can #2 rescue a failing #1 in the queue? |
|---|---|
| Independent PRs, *Only merge non-failing* **ON** | No. #1 is evicted and #2 is rebuilt as `main + #2`. |
| Independent PRs, setting **OFF** | Yes, if #2's group (which contains #1) passes, and only within the same merge. But `main` gets a commit that's broken on its own. |
| Native stack (#2 on top of #1) | **No.** Removing #1 removes #2. Put the fix **in #1** (`gh stack down`, commit, `gh stack rebase --upstack`, `gh stack push`) and re-queue the stack. |
| #2 branched from #1 but targets `main` | Implicitly yes, because #2 already contains #1's commits. Avoid this: it's a stack GitHub doesn't know about. |

The stacked-PR rule of thumb applies: *if code in one layer depends on code in another, the dependency must be in the same layer or a lower one.*

---

## 11. Rollout playbook

```mermaid
gantt
  title Merge queue rollout (example)
  dateFormat  YYYY-MM-DD
  axisFormat  %d %b
  section Prepare
  Measure λ, T (p50/p99), flaky rate        :a1, 2027-01-04, 5d
  Add merge_group + gate job to required CI  :a2, after a1, 3d
  Dry run: trigger merge_group on a test repo :a3, after a2, 2d
  section Enable
  Enable queue on main (concurrency from §7) :b1, after a3, 1d
  Watch metrics daily, tune concurrency      :b2, after b1, 10d
  section Optimise
  Quarantine flaky tests, shift-left suites  :c1, after b1, 15d
  Set merge limits for deploy cadence         :c2, after b2, 3d
  Write jump-the-queue policy                 :c3, after b1, 2d
```

**Checklist**

- [ ] Every workflow that reports a required check listens for `merge_group` (or third-party CI builds `gh-readonly-queue/main/*`).
- [ ] A single always-reporting `gate` job is the required check. No path filters on required workflows.
- [ ] The branch rule names the branch exactly (no wildcards).
- [ ] Build concurrency ≥ λ × T × builds-per-PR, plus headroom, and the runner pool can actually serve it.
- [ ] Status check timeout ≈ p99 CI time + margin.
- [ ] The *Only merge non-failing* setting is chosen deliberately, based on the measured flake rate.
- [ ] Merge limits are agreed with whoever owns deploys.
- [ ] There's a written policy on who may jump the queue, and when.
- [ ] A dashboard of the §9 metrics exists, with an owner.
- [ ] Developers have been told: "Click *Merge when ready* and walk away. If you're removed, read the timeline."

---

## 12. Pitfalls and troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Every PR is evicted after exactly *timeout* minutes | Required workflows don't listen for `merge_group` | Add the trigger (and `branches:` filter) to every workflow that reports a required check |
| "Merge when ready" just enables auto-merge and nothing happens | Required check only runs on `merge_group`, so it never reports on the PR | Also trigger on `pull_request` (keep it light) |
| PRs pass in the queue but tests never ran | Required job skipped on `merge_group` (`if:` reads PR fields); skipped = success | Use a gate job and check every `if:` with `merge_group` in mind |
| Queue depth grows all day, drains overnight | Concurrency below λ × T × builds-per-PR | Raise concurrency, shorten CI, or lower the failure rate |
| CI bill jumped after enabling the queue | High failure rate → many invalidated builds | Shift-left, quarantine flaky tests, consider OFF; watch `destroyed: invalidated` |
| Everything rebuilds several times a day | Frequent jumps | Restrict jump permission; incident-only policy |
| One hung runner stalls the queue | Timeout too long | Set timeout ≈ p99 + margin; add job-level `timeout-minutes` too |
| Same PRs keep evicting each other | They conflict with each other | Land the shared change first, update the rest once, re-queue |
| Can't enable the queue on `release/*` | Wildcard branch rule | Use a rule per named branch (or a ruleset targeting explicit refs) |

---

## 13. FAQ: resolving the usual ambiguities

| Question | Answer |
|---|---|
| Do the PR's own green checks count in the queue? | No. They only let the PR *enter* the queue. The same required checks must pass again on the merge group's SHA. |
| Is what lands exactly what was tested? | Yes. The tested merge-group commit is what lands on the base. |
| Does the queue resolve conflicts? | No. It detects them and removes the PR. The author resolves them and re-queues. |
| Does a failure remove the PRs behind it? | No. They stay in order, and only their *builds* are discarded and rebuilt. (Exception: in a **stack**, layers above a removed PR are removed too.) |
| Where does a re-queued PR go? | To the back of the queue. |
| I push a new commit to a queued PR. What happens? | GitHub removes PRs that no longer meet merge requirements. A new push needs fresh PR checks (and may dismiss approvals), so expect it to leave the queue. GitHub's docs don't describe this case explicitly. |
| Build concurrency vs merge limits? | Concurrency = how many groups run CI at once. Merge limits = how many passed PRs are merged into the base per operation. Limits don't combine builds. |
| Can one PR be in two queues? | No. One base branch means one queue, with one entry. |
| Can I see or remove queue entries from the CLI? | `gh pr merge` can *add* a PR. Use the web UI or GraphQL to view or remove. |
| Who can do what? | Admins configure. Anyone with write access can queue PRs that meet the requirements. Admins can bypass if protection allows. Jump permission can be restricted. |
| Is a squash merge in a batch one commit or many? | Each PR keeps its own commit (squashed per PR). The batch is pushed to the base in one operation. |

---

## 14. References

* GitHub Docs: [Managing a merge queue](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)
* GitHub Docs: [Merging a pull request with a merge queue](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/incorporating-changes-from-a-pull-request/merging-a-pull-request-with-a-merge-queue)
* GitHub Docs: [Events that trigger workflows: `merge_group`](https://docs.github.com/en/actions/using-workflows/events-that-trigger-workflows#merge_group)
* GitHub Docs: [Webhook events and payloads](https://docs.github.com/en/webhooks/webhook-events-and-payloads)
* GitHub Docs: [Merging stacked pull requests](https://docs.github.com/pull-requests/how-tos/merge-and-close-pull-requests/merging-stacked-pull-requests) · [Stacked pull requests reference](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests) · [Troubleshooting stacked pull requests](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-stacked-pull-requests)
* GitHub Changelog: [Pull request merge queue is now generally available](https://github.blog/changelog/2023-07-12-pull-request-merge-queue-is-now-generally-available/) (July 2023)
* GitHub Changelog: [Merge queue public beta: API support](https://github.blog/changelog/2023-04-19-pull-request-merge-queue-public-beta-api-support-and-recent-fixes/) (April 2023)

---

## Appendix A: simulation model

The simulator ([`tools/sim.py`](https://github.com/igwejk/merge-queues-no-fluff/blob/main/tools/sim.py)) is a 1-minute-tick discrete-event model.

| Aspect | Model |
|---|---|
| Arrivals | Poisson, λ = 15/h, 08:00–18:00. The queue drains overnight. |
| Merge group | `base + every entry ahead + this entry`, built when a concurrency slot is free, in queue order |
| Build duration | Normal(45, 5) min, floored at 25. Optional hang: +120 min with probability `p_stall` |
| Failure | A group fails if any PR in it is broken (`p_bad`, per PR), a flaky test fires (`p_flake`, per build), or the duration exceeds the timeout |
| Resolution | In queue order. Strict: evict the failed head and rebuild everything behind. Lenient: merge the head with a later passing group within the max merge size, otherwise evict. |
| Merge limits | Merge when ≥ min contiguous passed entries, or the head has waited ≥ wait time. At most max per merge. |
| Jump | With probability `p_jump`, an arriving PR goes to the head and every in-flight group is rebuilt |
| Re-queue | Broken PRs are fixed and re-queued after 60–150 min; flaky-evicted PRs after 15–45 min |
| Not modelled | Runner start-up queueing, non-FIFO internal scheduling details, conflicts with the base, priority/solo entries |

All charts are reproducible: `python tools/build_assets.py`. Raw numbers are in [`assets/simulation-results.json`](assets/simulation-results.json).
