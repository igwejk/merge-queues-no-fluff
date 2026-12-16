---
title: "GitHub Merge Queues, No Fluff - A Technical Paper"
description: "How GitHub tests queued pull requests together, how to configure required checks, and how failures and batching affect a simulated monorepo."
---

# GitHub Merge Queues, No Fluff

*Version 1.0 · December 2026*

---

## Abstract

Two pull requests (PRs) can pass continuous integration (CI) separately and break `main` together. If A renames a function and B adds a call to its old name, neither PR's checks see the problem until someone tests both changes together.

GitHub's **merge queue** asks CI to test `main + A` and `main + A + B` before updating `main`. The builds can run in parallel. If GitHub removes A, the second result no longer applies: CI needs to test `main + B`. That trade-off between shorter waits and repeated work matters most on busy branches.

In [Atlas](#8-case-study-the-atlas-monorepo), a fictional monorepo, 15 PRs arrive per working hour and a typical queue build takes 45 minutes. Across the simulated configurations, the median wait fell from **27.8 hours to 66 minutes**, while the share of queue CI time spent on evicted or discarded builds rose from **14.77% to 32.70%**. Wait measures the last enqueue attempt through merge, not time spent fixing and resubmitting a PR.

![Atlas day one versus final: shorter median and p90 waits, more PRs merged per day, fewer staging deploys and a higher share of wasted CI time](assets/infographic-kpis.png)

Three comparisons explain why the settings matter:

* **Build capacity.** Five concurrent builds can finish about 6.7 full builds per hour, well below 15 arrivals. At 24 slots, Atlas had room for retries, but more work was at risk when an early PR left the queue.
* **Failures.** At 24 slots, reducing the assumed share of broken PRs from 3% to 1% and flaky builds from 2% to 1% cut builds per merged PR from 1.68 to 1.21. The 90th percentile (p90) wait fell from 139 to 95 minutes.
* **Batching.** With the other final settings fixed, merging one PR at a time meant about 148 updates to `main` per day. A target of three to eight PRs and a ten-minute wait meant about 43. The corresponding median waits were 73 and 66 minutes. Each update triggers one staging deployment in this example.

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

A passing check describes the revision CI tested. A PR build might test the feature branch's latest commit (its *head*) or a temporary merge with the target branch (its *base*). Even that temporary merge can go stale while the tests run.

Suppose both PRs start from commit `C0`. A renames `calculateFee` to `computeFee` and updates every existing caller. B adds a new call to `calculateFee` in another file. Git can combine the edits without a merge conflict, but the result won't compile. That's a **semantic conflict**.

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

CI tested `C0 + A` and `C0 + B`. After A lands, the result for B answers the wrong question. If `main` accepts B on that evidence, the first build of `C0 + A + B` happens after the merge.

At an arrival rate of 15 PRs per hour, about 11 more PRs arrive during a 45-minute build. How many actually merge in that time depends on the branch rules and available CI capacity.

---

## 2. Ways to merge into a busy branch

| Strategy | When does CI test the combination? | What happens when the branch is busy? |
|---|---|---|
| Merge after the PR's own checks | Possibly never, unless CI also runs after merge | Authors can merge without updating their branches, but incompatible changes can block deployments. |
| Require branches to be up to date before merging | Before merge, against the latest base | When one PR lands, other authors or automation may need to update their branches and rerun checks. |
| Post-merge CI with automatic reverts | After merge, on `main` | Work can continue while CI runs, but `main` may stay broken until the revert. A flaky test can revert good code. |
| External batching bot | Before merge, on a batch assembled by the bot | The bot can split failing batches to find the cause. Someone has to maintain the bot, its permissions and its retry policy. |
| GitHub merge queue | Before merge, on temporary branches that include earlier queued changes | CI can test several combinations at once. Removing an early PR invalidates later builds that include it. |

Both the up-to-date rule and the [merge queue](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue) address stale validation. The difference is who prepares the next combination. The queue builds temporary branches without asking authors to update their own branches after every merge.

![Capacity of serial up-to-date merging vs a merge queue](assets/chart-capacity.png)

The chart compares two estimates, not measured GitHub limits. If each merge forces the next PR to repeat 45 minutes of CI and the author takes 15 minutes to respond, the serial process lands one PR per hour. With 24 busy slots and 45-minute builds, the queue can finish `24 × 60 / 45 = 32` full builds per hour. At 1.7 full builds per merged PR, that's about 19 PRs per hour. Partial builds, idle slots and runner delays change that estimate.

---

## 3. Core concepts and vocabulary

| Term | Meaning |
|---|---|
| **Merge queue** | The ordered list of PRs waiting to merge into one branch. The usual order is first in, first out (FIFO). [Jumping the queue](#88-jumping-the-queue) changes that order. |
| **Queue entry** | A PR's place in the queue. One entry can contribute changes to several builds. |
| **Merge group** | The combination CI tests: the latest base, the changes ahead of an entry and the entry's own changes. [Native stacks](#10-stacked-pull-requests-and-the-merge-queue) can enter as a unit. |
| **Temporary branch** | GitHub's branch for a group. Its name starts with `gh-readonly-queue/<base>` and its commit ID (SHA) differs from the PR head SHA. |
| **`merge_group` event** | The `checks_requested` action asks CI to test a group. This event is separate from `pull_request` and `push`. |
| **Required checks** | The checks the branch requires on the PR for admission and on the group for merging. The same check name can cover different jobs in each run. |
| **Build concurrency** | How many groups the queue can send to CI at once. One group can start many jobs. |
| **Merge limits** | How many PRs to merge into the base in one update (a *batch*) and how long to wait for the minimum batch size. |
| **Eviction** | Removal without merging, for example after a check failure, timeout or conflict. The `dequeued` webhook also covers successful merges. |
| **Invalidation** | A group no longer represents the changes that would merge. GitHub prepares a replacement for entries that remain queued. |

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
  Q -->|merge validated changes| M[(main)]
  M -->|push, if configured| DEP[Deploy pipeline]
  BP["Branch protection or ruleset<br/>Require merge queue + settings"] -.configures.-> Q
```

**Availability.** On GitHub.com, organization-owned public repositories can use merge queues. For private repositories, the organization needs GitHub Enterprise Cloud. [GitHub Enterprise Server 3.22](https://docs.github.com/en/enterprise-server@3.22/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue) supports queues in organization-owned repositories. Repository administrators configure the queue. People with write access can add eligible PRs.

---

## 4. Lifecycle of a pull request in the queue

### 4.1 States

Waiting for approval, waiting for CI capacity and waiting for a batch can all look like a stalled merge. Only the last two happen inside the queue. This example assumes each entry must pass its own group checks.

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
  Removed --> Open: author addresses the cause
  Merged --> [*]
```

The diagram separates waits that the [GraphQL API](https://docs.github.com/en/graphql/reference/pulls) doesn't name individually. `MergeQueueEntry.state` reports `QUEUED`, `AWAITING_CHECKS`, `MERGEABLE`, `UNMERGEABLE` or `LOCKED`.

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
  alt required checks pass and the batch is ready
    Q->>M: merge validated changes (merge / squash / rebase)
    Q-->>PR: merged, pull_request.dequeued
  else failure / timeout / conflict
    Q-->>PR: removed, reason on timeline
    Q->>Q: rebuild affected groups without #42
  end
```

### 4.3 Step by step

1. **Check the merge box.** Look for missing reviews, required code owner approvals, unresolved conflicts or pending PR checks.
2. **Request a merge.** Select **Merge when ready**, then **Confirm merge when ready**, or run `gh pr merge` on the PR branch. If requirements are still pending, GitHub enables auto-merge and waits to enqueue the PR. On a branch that requires a queue, this works even when the repository's **Allow auto-merge** setting is off.
3. **Confirm admission.** A queued PR has a link to the queue. Before admission, **Disable auto-merge** cancels the pending request. After admission, **Remove from queue** takes the PR out and can cause rebuilds.
4. **Find the group build.** GitHub prepares a temporary branch and requests checks subject to the concurrency limit. Look for a `merge_group` run on the group SHA, not another run on the PR.
5. **Check the outcome.** Once the group satisfies the configured checks and merge limits, GitHub merges the changes in queue order. If GitHub removes the PR instead, read the reason on its timeline before re-queuing it.

For automation that should fail rather than wait for admission, use the GraphQL mutation `enqueuePullRequest`. It returns an error if the PR can't enter immediately. See [Merging a pull request with a merge queue](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/merging-a-pull-request-with-a-merge-queue).

![How a merge queue operates](assets/concept-01-queue-operates.gif)

The important property is that required checks cover the **combined changes**. Don't depend on the group SHA matching the eventual tip of `main`, or assume every intermediate commit passed independently. The [grouping strategy](#7-configuration-settings-reference) determines which results are required.

---

## 5. Speculative merge groups, concurrency and multiple queues

### 5.1 Speculation

With enough capacity, GitHub can start testing entry 2 before entry 1 finishes. That's *speculation*: the build assumes the earlier changes will land. For three independent PRs, each group adds one change to the combination before it.

| Queue position | Merge group tested | Why the result remains useful if earlier PRs merge |
|---|---|---|
| 1 | `main + #1` | No earlier PRs are pending. |
| 2 | `main + #1 + #2` | The build already includes #1. |
| 3 | `main + #1 + #2 + #3` | The build already includes both #1 and #2. |

Suppose #3 finishes first. That doesn't let it jump ahead. If GitHub removes #2, the result for #1 still applies, but #3 needs a new build with #1 and without #2. A failed check and a removal are different events: under some settings a later passing group can still qualify the combined changes for merge.

### 5.2 "Concurrent queues" means two different things

**One queue, several builds.** With **Build concurrency** set to two, four PRs can be queued while only two groups have checks in progress. The others keep their places. Increasing the limit lets GitHub request more builds without changing the merge order or providing more runners.

![Build concurrency inside one queue](assets/concept-02-build-concurrency.gif)

**Several branches, separate queues.** If both `main` and `release/2.0` require queues, each has its own order and concurrency limit. A release PR can merge while `main` waits. Shared runner pools or CI quotas can still slow both queues.

![Several queues, one PR per queue](assets/concept-03-multiple-queues.gif)

**Can one PR be in several queues?** No. To ship the same fix to `release/2.0`, open a separate backport PR. In the animation, #7 appears in three builds for `main` but occupies only one queue position. The backport, #8, has its own entry on `release/2.0`.

---

## 6. Wiring CI for the merge queue

### 6.1 The rule

The branch requires the same check names at two different points. A result on the PR can satisfy admission, but it can't satisfy the queue. CI has to report again **on the merge group's SHA**.

* **GitHub Actions:** add [`merge_group`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#merge_group) to each workflow that supplies a required check. Keep the PR trigger. Include workflows required by organization rulesets.
* **External CI:** configure the provider to build pushes to temporary branches beginning with `gh-readonly-queue/<base>`. For `main`, match `gh-readonly-queue/main/` and its suffix. Check out the pushed revision and report the required result against that SHA, not the feature branch.

```mermaid
flowchart LR
  subgraph Events
    E1[pull_request] --> J
    E2[merge_group<br/>checks_requested] --> J
  end
  J["Workflow: ci<br/>Required job: gate"] -->|PR run| S1["Check on PR revision<br/>allows queue entry"]
  J -->|group run| S2["Check on merge-group SHA<br/>allows merge"]
  T3[External CI] -->|builds the temporary branch| S2
```

### 6.2 Recommended workflow (fast on PRs, full in the queue)

In this example, `gate` is the only required check from the workflow. Both events run the build, linter and unit tests. Only the queue runs the integration suite, split into 16 parallel jobs (*shards*). If integration failures regularly force rebuilds, move the tests that catch them into the PR run too.

Adapt this example in `.github/workflows/ci.yml`. Replace `main` in both filters with the target branch and replace the `make` targets and shard numbers with your project's commands. The example assumes the runner already has the build tools and dependencies it needs.

```yaml
name: ci
on:
  pull_request:
    branches: [main]
  merge_group:
    types: [checks_requested]
    branches: [main]

permissions:
  contents: read

concurrency:
  # Supersede older PR runs, but give each queue run its own group.
  group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.event.pull_request.number || github.run_id }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - run: make build lint unit-test

  integration:
    if: github.event_name == 'merge_group'
    runs-on: ubuntu-latest
    strategy:
      matrix:
        shard: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      - run: make integration-test SHARD=${{ matrix.shard }}

  gate:
    if: always()
    needs: [build, integration]
    runs-on: ubuntu-latest
    steps:
      - name: Check the expected results for this event
        env:
          BUILD: ${{ needs.build.result }}
          INTEGRATION: ${{ needs.integration.result }}
        run: |
          echo "event=$GITHUB_EVENT_NAME build=$BUILD integration=$INTEGRATION"
          test "$BUILD" = success
          case "$GITHUB_EVENT_NAME" in
            pull_request) test "$INTEGRATION" = skipped ;;
            merge_group)  test "$INTEGRATION" = success ;;
            *) exit 1 ;;
          esac
```

`always()` lets `gate` inspect its dependencies even if a job failed or was skipped. A conditional skip can otherwise satisfy a required check. The gate accepts `integration=skipped` only on a PR. In a queue run, a failed, cancelled or skipped integration job must block the gate. If you also run integration tests on PRs, change the PR expectation to `success`.

Before requiring `gate`, let it run on a PR and confirm its name and reporting app in the checks list. Use a unique job name across workflows. On a test branch with the queue enabled, confirm that the group run checks out the group SHA, runs all 16 shards and reports `gate` again. A successful PR run alone doesn't test this path.

### 6.3 Merge-group context

| Variable | Value in a `merge_group` run |
|---|---|
| `GITHUB_REF` | Temporary group ref, for example `refs/heads/gh-readonly-queue/main/pr-42-<sha>`. Don't parse the suffix to infer membership. |
| `GITHUB_SHA` | Group commit to test. The default checkout uses the triggering revision. |
| `github.event.merge_group.base_ref` | Full target ref, for example `refs/heads/main`. The `branches` filter matches the target branch name. |
| `github.event.merge_group.base_sha` and `github.event.merge_group.head_sha` | Parent and head commits for the group. Use them to compare changes, fetching the parent if the checkout is shallow. |
| `github.event.pull_request` | Absent. Conditions that read PR fields may skip work, and scripts expecting a single PR number can fail. |

**Filtering matters at two levels.** If a branch or path filter skips an entire required workflow, its check can remain pending. If a job-level condition skips just one job, GitHub can count it as successful. Keep required workflows eligible for every protected target. If you select tests by changed paths, make the decision explicit in the gate and consider the whole group. See [Troubleshooting required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks).

---

## 7. Configuration settings reference

Configure CI first. Then, as a repository administrator, choose one of these ways to protect the base branch:

* **Branch protection:** under **Settings → Branches**, edit or create the rule for the exact branch name, such as `main`. A branch protection pattern containing `*` can't require a merge queue.
* **Repository ruleset:** in the repository's **Settings**, open **Rulesets** and edit or create a branch ruleset. Target the intended branch. [Require merge queue](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-merge-queue) is a repository-level rule, not an organization-level rule.

Select **Require merge queue**, choose the settings below and require the checks that report on both events. For the example in §6, select `gate`, not the individual shards. Keep existing review and other protection requirements. Save the rule and make sure the ruleset is active if you're using one. An eligible PR should now offer **Merge when ready**.

| Setting | Range | What it does | Ruleset API parameter |
|---|---|---|---|
| **Merge method** | Merge, rebase or squash | Sets the history for queued merges. Authors don't choose a method per PR. | `merge_method` |
| **Build concurrency** | 1–100 groups | Limits simultaneous requests for group checks, not jobs or runners. | `max_entries_to_build` |
| **Only merge non-failing pull requests** | On or off | **On:** each PR's group must pass. **Off:** earlier failures can be included if the last result covers the whole batch and passes. | `grouping_strategy`: `ALLGREEN` (on) or `HEADGREEN` (off) |
| **Status check timeout** | 1–360 minutes (REST) | Treats a missing CI response as a failure after this interval. | `check_response_timeout_minutes` |
| **Merge limits: maximum** | 1–100 PRs | Caps PRs per base update, with an exception for [stacks](#10-stacked-pull-requests-and-the-merge-queue). | `max_entries_to_merge` |
| **Merge limits: minimum** | 1–100 PRs | Sets the target batch size before the queue stops waiting. | `min_entries_to_merge` |
| **Merge limits: wait time** | 0–360 minutes (REST) | Allows a smaller batch once the wait for the minimum expires. Required checks still apply. | `min_entries_to_merge_wait_minutes` |

The counts above follow the [documented queue settings](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue). The [REST schema](https://github.com/github/rest-api-description/blob/main/descriptions/api.github.com/api.github.com.json) lists zero as the lower bound for the three count fields. Use positive counts to match the documented controls.

**Merge limits don't combine CI builds.** Three independent PRs can produce three builds and one update to `main`. If each update triggers a deploy, a larger batch can reduce deploy frequency at the cost of more changes to investigate or roll back together. The matrix summarizes possible trade-offs, not measured effects for every workload.

![What each setting does to the system](assets/infographic-settings-matrix.png)

This [repository ruleset](https://docs.github.com/en/rest/repos/rules#create-a-repository-ruleset) combines the example `gate` with Atlas's final settings. It targets `main` and takes effect immediately if created as shown. The queue tests the latest base, so this example doesn't also require authors to update their PR branches. It doesn't define review rules or replace checks required elsewhere.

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

Estimate the number of busy build slots during peak traffic as **arrival rate × builds per merged PR × mean time per build**. Use consistent units: PRs per hour and hours per build. Count retries and discarded builds, and use the time each actually occupies a slot. This is a planning estimate for sustained demand, not a minimum for a queue that can catch up overnight.

Leave room for bursts and check runner capacity separately. At 24 groups with 16 shards each, as many as 384 integration jobs could compete for runners, before counting build jobs or ordinary PRs. Raising the queue limit while jobs are already waiting for runners can increase timeouts.

```mermaid
flowchart TD
  A["Measure peak arrivals, build time<br/>and builds per merged PR"] --> B["Estimate busy slots<br/>and allow for bursts"]
  B --> C{Runner budget allows it?}
  C -- no --> D["Shorten builds or catch failures earlier<br/>Then measure again"]
  D --> B
  C -- yes --> E["Set the check timeout above the usual<br/>slow end of healthy CI response times"]
  E --> F{"Must every intermediate result pass?"}
  F -- yes --> G["Keep Only merge non-failing on"]
  F -- no --> H["Compare both settings with your flake rate"]
  G --> I{Does each update deploy?}
  H --> I
  I -- yes --> J["Choose a batch you can roll back<br/>and cap the wait for smaller batches"]
  I -- no --> K["Start with a minimum of one<br/>and measure the effect on wait time"]
```

---

## 8. Case study: the Atlas monorepo

Atlas is fictional. Its queue receives about 150 PRs in a ten-hour working day. Can it keep up without starting a staging deployment for every PR? The answer depends on how much CI work the queue has to repeat and how long a ready PR can wait for others.

The tables use [saved simulation results](assets/simulation-results.json). Each value averages three runs with 15 days of arrivals each. The daily charts show individual traces, and the animations use scripted examples. [Appendix A](#appendix-a-simulation-model) explains how the simulator counts time, retries and unfinished work.

### 8.1 The setting

| Assumption | Value |
|---|---|
| Repository | A monorepo shared by about 300 engineers in two overlapping time zones |
| New arrivals | **15 PRs per hour** on average, 08:00–18:00. Builds and retries can continue overnight. |
| PR checks | About 15 minutes for build, lint and unit tests, before the queue clock starts |
| Merge-group CI | A full build and 16 integration shards. The model uses one elapsed duration per group: typically **45 minutes**, with a standard deviation of 5 minutes and a healthy p99 of about 57 minutes. |
| Broken PRs | 3% of new PRs cause every group containing them to fail until the PR is fixed. |
| Flaky tests | An otherwise good build has a 2% chance of failing intermittently. A rebuild of the same code can pass. |
| Staging | Each update to `main` starts one 20-minute deployment. The simulator counts updates, not deployment duration or success. |

**How many slots does that suggest?** With no retries, 15 arrivals per hour × 0.75 hours per build gives 11.25 busy slots on average during working hours. Even 11 slots would fall behind at that rate, though the queue could catch up overnight.

Using the final run's 1.68 build starts per merged PR and budgeting a full 45 minutes for each gives `15 × 0.75 × 1.68 ≈ 19` slots. Choosing 24 leaves about 27% above that estimate. The 1.68 is an **outcome** of this configuration, not a constant to apply to other queues. Discarded builds may use only part of a slot's 45 minutes.

### 8.2 Configuration journey

“Day one” and “week two” label separate configurations, not successive periods in a production rollout. The lower-failure run uses the final settings but reduces both failure probabilities to 1%.

| Setting | Day one | Week two | **Final** | Why the final value |
|---|---|---|---|---|
| Merge method | Squash | Squash | **Squash** | One commit per PR. The simulator doesn't model commit history. |
| Build concurrency | 5 | 12 | **24** | Allows for bursts and rebuilds above the 19-slot estimate. |
| Only merge non-failing PRs | On | On | **Off** | Accept a passing combined result after an intermittent failure (§8.6). |
| Status check timeout | 60 min | 60 min | **60 min** | Slightly above the healthy p99 of 57 minutes. |
| Merge limits (min / max / wait) | 1 / 5 / 5 min | 1 / 5 / 5 min | **3 / 8 / 10 min** | Batch staging updates without waiting indefinitely for three PRs. |

| Outcome (simulated) | Day one | Week two | **Final** | Final with fewer failures |
|---|---|---|---|---|
| Median wait (last enqueue to merge) | 27.8 h | 132 min | **66 min** | 52 min |
| p90 wait | 44.8 h | 290 min | **139 min** | 95 min |
| CI builds per merged PR | 1.30 | 1.71 | **1.68** | 1.21 |
| Share of group CI time wasted | 14.77% | 28.64% | **32.70%** | 13.48% |
| Evictions per day | 7.5 | 7.7 | **4.6** | 1.6 |
| PRs merged per day | 143.69 | 149.91 | **151.09** | 151.73 |
| Updates to `main` per day | 95.93 | 67.67 | **42.71** | 46.53 |
| Mean peak queue depth during working hours | 335 | 87 | **63** | 49 |

**Five slots left a backlog at the end of the run.** The wait percentiles describe only PRs that merged before the cutoff. They exclude unfinished entries and, for retried PRs, the time before the last enqueue. They're not a forecast of how long that backlog would take to clear.

**Twelve slots cut the median to 132 minutes.** The final configuration halved it again, but changed concurrency, grouping and batching together. To isolate concurrency, the charts below keep the other final settings fixed. That's why the 12-slot point in the chart is about 148 minutes rather than the table's 132.

![Queue depth over a simulated day at 8, 12 and 24 slots, with new arrivals from 08:00 to 18:00](assets/chart-queue-depth.png)

![Median and p90 wait on a logarithmic scale, alongside build starts per merged PR and wasted time at 6 to 40 slots](assets/chart-concurrency.png)

At 24 slots, the median was 66 minutes and p90 was 139. At 32 slots, the median fell to 60 minutes but p90 rose to about 150. Even at 40 slots, the median was still 57 minutes. More parallelism didn't consistently improve the longest waits.

![Median wait by concurrency and failure profile. At 24 slots the median ranges from 50 minutes with no failures to 180 minutes with 8% broken PRs and 4% flaky builds.](assets/chart-heatmap.png)

**Fewer failures meant less repeated work.** At 24 slots, moving from 3% broken PRs and 2% flaky builds to 1% each reduced build starts per merged PR by about 28%, from 1.68 to 1.21. The lower-failure scenario is called `shiftleft` in the data. Running failure-prone tests earlier or fixing flaky tests might achieve that reduction. The simulator changes the probabilities directly and doesn't measure the cost or effectiveness of either intervention.

### 8.3 What a morning looks like

This four-hour trace uses the final settings and seed 13. Each row follows one queue entry. The dot marks admission, the bars show builds and the diamond marks merge. A grey bar is work the queue discarded. Follow the same row to the right to find the replacement build.

![Four hours in the Atlas queue. Failures on #336 and #338 trigger separate waves of rebuilds at 11:11 and 12:15.](assets/chart-gantt.png)

* **10:33:** The group for #336 fails. With **Only merge non-failing pull requests** off, the simulator waits for later groups that include #336. None can pass because #336 is broken.
* **11:11:** The queue starts rebuilding affected entries without #336. The gap after the failure is time spent waiting for other results.
* **11:52:** The rebuilt group for #338 fails. Removing #336 exposed a second broken PR.
* **12:15:** Another round of rebuilds starts, this time without #338.

The next examples use a different set of PRs, #201–#206. The animations illustrate possible outcomes, not a replay of this trace or a specification of GitHub's scheduling.

### 8.4 Happy path

![Six independent PRs run CI in parallel and merge in two batches of three](assets/case-01-happy-path.gif)

Six approved PRs arrive between 09:00 and 09:06. With 24 slots free, each group starts as soon as its PR arrives. At 09:46, #201 passes. The minimum batch size is three, so it waits until #202 and #203 pass at 09:49.

The remaining builds already include those changes. At 09:56, #206 passes and the second batch lands. Six PRs took six builds, two updates to `main` and no rebuilds.

### 8.5 When CI fails: first, middle or last

These three animations use **strict checks** (**Only merge non-failing pull requests** on), unlike the final Atlas configuration. They assume six independent PRs, 24 slots and merge limits of 3 / 8 / 10 minutes. Each group must pass.

If all *N* groups have started, evicting the PR at position *k* invalidates *N − k* later builds. This count excludes the failing build itself. A PR still waiting for a slot has no build to discard. The chart applies the same arithmetic to 12 groups.

![With 12 groups already building, removing the first entry invalidates 11 later builds. Removing the last invalidates none.](assets/chart-failure-position.png)

**First: #201 fails.** Every later build includes #201. The queue discards five builds and starts again with `main + #202`, then `main + #202 + #203`, and so on. In this example, the other PRs lose roughly one 45-minute CI cycle.

![After #201 fails, the queue rebuilds #202 through #206 without it](assets/case-02-first-fails.gif)

**Middle: #203 fails.** This is the conflict from §1. PR #201 renamed `calculateFee`, and #203 still calls it. The results for #201 and #202 remain valid. They merge as a pair when the ten-minute batch wait expires. Only #204–#206 need new builds.

![The first two PRs merge after the batch wait while three later groups rebuild without #203](assets/case-03-middle-fails.gif)

**Last: #206 fails.** No later build includes #206, so there are no rebuilds. The failed build still cost CI time, and #204 and #205 must wait for the batch timer because they no longer have a third PR.

![Removing #206 leaves #204 and #205 waiting for a smaller batch, with no rebuilds](assets/case-04-last-fails.gif)

The simulator resolves failures at the front of the queue. A failed result farther back may be a consequence of an earlier broken PR. This decision tree shows what the model does once a failed entry reaches the front.

```mermaid
flowchart TD
  F[First entry has a failed result] --> S{Strict checks?}
  S -- yes --> E[Evict the first entry]
  S -- no --> L{"Another build started within<br/>the maximum batch size?"}
  L -- no --> E
  L -- yes --> W[Wait for that result in queue order]
  W --> P{Passed?}
  P -- yes --> MG[Merge through the passing entry]
  P -- no --> L
  E --> R[Discard affected builds and restart without that entry]
  R --> N[Schedule a retry at the back]
```

GitHub documents the [grouping rules and rebuild behavior](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue). The order in which the simulator examines results, how far it looks ahead and when it retries a PR are modeling choices.

### 8.6 Flaky tests and "Only merge non-failing pull requests"

Suppose #202's group fails intermittently. The next group includes the same changes plus #203 and passes. With **Only merge non-failing pull requests** off, the queue can merge the combined changes without rebuilding #203. With the setting on, a passing result for #203 can't substitute for #202's result.

![A passing group containing #203 also covers #202 after an intermittent failure. Strict checks would require a rebuild.](assets/case-05-flaky-non-failing-off.gif)

![Median wait and daily evictions with strict and lenient checks at flaky failure rates from 0% to 8%](assets/chart-non-failing.png)

| Flaky rate per build | Median wait, ON | Median wait, OFF | Evictions/day, ON | Evictions/day, OFF |
|---|---|---|---|---|
| 0% | 56 min | 65 min | 4.4 | 4.5 |
| 2% (Atlas) | 73 min | 66 min | 7.6 | 4.6 |
| 6% | 198 min | 70 min | 14.7 | 5.1 |

The broken-PR rate stays at 3% in every row. With no flaky tests, strict checks were faster: the simulator didn't wait for later results that couldn't pass. At a 6% flake rate, the median was 198 minutes with strict checks and 70 minutes without them. Those results don't establish a universal threshold for switching.

The trade-off is what you know about intermediate revisions. A passing combined result doesn't establish whether the earlier failure was intermittent or a later change fixed it. If you deploy individual revisions or rely on each step passing during a bisect, keep that distinction in mind. Turning the setting off doesn't fix a flaky test.

### 8.7 Status check timeout and hung builds

The **status check timeout** limits the wait for a CI response. The **merge-limit wait** controls how long to wait for a larger batch. Changing the second won't help when a runner stops responding.

In the animation, **strict checks are on**. The runner testing #202 stops responding. At the 60-minute timeout, the queue removes #202 and rebuilds #203 and #204 without it. The result for #201 is still valid.

![Under strict checks, a missing result for #202 causes a timeout and two rebuilds](assets/case-07-timeout.gif)

The chart uses the **final, lenient settings** and adds 120 minutes to 2% of builds. These stalls are finite: a long enough timeout lets some delayed builds finish. With a 60-minute timeout, median wait was 72 minutes and p90 was 153. At 180 minutes, those waits rose to 140 and 317 minutes. This is a different workload from the 66-minute baseline.

![With 2% of builds delayed, median and p90 queue waits rise as the timeout increases from 60 to 180 minutes](assets/chart-timeout.png)

Use the 99th percentile (p99) of healthy response times plus a margin as a starting point. Include runner wait and reporting delays in real measurements. A 55-minute timeout gave the lowest median in this experiment, but it also cuts off some healthy builds. A timeout counts as a failed result, not necessarily an eviction under lenient checks.

### 8.8 Jumping the queue

Hotfix #207 jumps ahead of six PRs. None of the six builds includes the hotfix, so all six must restart. If each had already used 25 minutes across 16 continuously busy shards, that would discard roughly `6 × 25 × 16 = 2,400` runner-minutes.

![Hotfix #207 moves to the front and forces six builds to restart with its changes](assets/case-06-jump-the-queue.gif)

On GitHub Enterprise, [administrators have jump permission by default](https://github.blog/changelog/2023-07-12-pull-request-merge-queue-is-now-generally-available/) and can grant it through a custom repository role. Jumping changes order. It doesn't bypass checks.

![As the jump probability rises from 0% to 10%, the median wait rises from 66 to 227 minutes](assets/chart-jumps.png)

| Jump probability for a new arrival | Median wait | p90 wait | Builds per merged PR |
|---|---|---|---|
| 0% | 66 min | 139 min | 1.68 |
| 1% | 78 min | 182 min | 1.93 |
| 2% | 108 min | 215 min | 2.39 |
| 5% | 132 min | 287 min | 2.86 |
| 10% | 227 min | 410 min | 3.94 |

At a 2% jump probability, the median grew from 66 to 108 minutes. At 5%, it doubled. One possible policy for Atlas is to let the incident commander move a fix to the front only during a severity 1 or 2 incident. The simulation varies jump probability, not incident frequency.

### 8.9 Merge limits and deploys

Hold concurrency at 24, leave strict checks off and change only the merge limits. Count one staging deployment per update to `main`, regardless of how many PRs the update carries.

![Larger batches reduce daily staging updates. Waiting longer for a batch can increase queue time.](assets/chart-merge-limits.png)

| Min / max / wait (minutes) | Updates per day | Mean PRs per update | Median wait |
|---|---|---|---|
| 1 / 1 / 0 | 147.9 | 1.00 | 73 min |
| 1 / 3 / 0 | 81.5 | 1.84 | 52 min |
| 1 / 8 / 0 | 63.3 | 2.38 | 59 min |
| 2 / 8 / 10 | 48.5 | 3.11 | 66 min |
| **3 / 8 / 10 (Atlas)** | **42.7** | **3.54** | **66 min** |
| 5 / 8 / 15 | 34.4 | 4.40 | 64 min |
| 5 / 8 / 30 | 29.7 | 5.04 | 83 min |

The comparison with the **same median wait** is `2 / 8 / 10` versus `3 / 8 / 10`: 48.5 versus 42.7 updates per day. With a minimum of five, raising the wait from 15 to 30 minutes saved about five updates per day but added 19 minutes to the median.

The one-at-a-time case isn't day one. Day one averaged about 96 updates a day with five slots and strict checks. The final settings produced about 55% fewer updates than day one, but the change can't be attributed to batching alone. The simulator also uses the maximum batch size to bound its search for a later passing result. With a maximum of one, no later result can help.

### 8.10 Where Atlas's merge-queue CI time goes

The model counts time spent on evicted entries and invalidated builds as **wasted**. If a 45-minute build is discarded after 12 minutes, it contributes 12 minutes, not 45. If an entry merges as part of a passing combination, the model counts its build time with the merged entries even if its own check failed.

```mermaid
pie showData
  title Share of recorded merge-group CI time (final configuration)
  "Merged entries" : 67.30
  "Evictions and discarded builds" : 32.70
```

The share rose from 14.77% on day one to 32.70% with the final settings, even as evictions fell from 7.5 to 4.6 per day. A single eviction can discard many more builds when more groups run at once. In the lower-failure run, the wasted share fell to 13.48%.

**Elapsed build time isn't a runner bill.** If all 16 shards ran for all 45 minutes, one full build would consume 720 runner-minutes, or 12 runner-hours. Multiplying that assumption by daily merges and build starts per merge gives roughly 3,050 runner-hours per day for the final settings and 2,200 for the lower-failure run. These are full-build estimates. Actual usage depends on shard durations, early cancellations and other jobs, none of which the model measures.

---

## 9. Observability: seeing the queue and its workflows

Start with the PR timeline to establish whether the PR entered the queue. Then match the group's SHA to the CI run. A PR can appear in several groups, and one group can trigger several workflows.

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
| Which CI runs belong to the queue? | Filter **Actions** by `event:merge_group`. Match the temporary ref and SHA to the group, not the PR head. |
| Why was my PR removed? | The PR **timeline** records the reason: failing check, timeout, conflict or manual removal. |
| What did the group contain? | The merge group's commit, and `merge_group.base_sha` / `head_sha` in the run's event payload. |
| How long until it merges? | GraphQL `PullRequest.mergeQueueEntry.estimatedTimeToMerge` (seconds) |

**CLI.** With GitHub CLI authenticated, replace `OWNER/REPO` with the repository name and `RUN_ID` with the `databaseId` of the run you want to inspect.

```bash
gh run list --repo OWNER/REPO --event merge_group --limit 20 \
  --json databaseId,headBranch,headSha,status,conclusion,url
gh run watch RUN_ID --repo OWNER/REPO
gh run view RUN_ID --repo OWNER/REPO --log-failed
```

`gh run watch` follows a run in progress. `gh run view --log-failed` shows failed steps. These commands don't change the queue. In contrast, `gh pr merge 42 --repo OWNER/REPO` requests a merge for PR #42 and can enable auto-merge. Use the web interface or GraphQL to inspect the queue itself or remove an entry.

**GraphQL.** Replace `OWNER`, `REPO` and `main` in this query. Each entry's `estimatedTimeToMerge` is an estimate in seconds. `nextEntryEstimatedTimeToMerge` estimates the wait for a newly added PR, not the PR at the front.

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
        pageInfo { hasNextPage endCursor }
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

If `hasNextPage` is true, pass `endCursor` as the `after` argument to `entries` on the next request. The `enqueuePullRequest` and `dequeuePullRequest` mutations add and remove entries.

**Webhooks for dashboards**

| Event | Action | Use it to… |
|---|---|---|
| `merge_group` | `checks_requested` | Record the requested group SHA. Count actual runs and jobs separately. |
| `merge_group` | `destroyed` | Inspect `reason` when present: `merged`, `invalidated` or `dequeued`. Match invalidated groups to job durations to estimate discarded work. |
| `pull_request` | `enqueued` / `dequeued` | Pair events per attempt. A successful merge also produces `dequeued`, so check the merge outcome before counting an eviction. |

Track median and p90 waits, peak depth, evictions by reason, jumps, flaky failures and builds per merged PR. Compare time from first enqueue with time from last enqueue so repeated removals don't disappear from your dashboard.

---

## 10. Stacked pull requests and the merge queue

A **stack** is a chain of PRs in the same repository. In `main ← #301 ← #302 ← #303`, #301 targets `main`, #302 targets #301's branch, and #303 targets #302's branch. The bottom PR's target, `main`, is the *trunk*. GitHub's [stacked pull requests are generally available](https://github.blog/changelog/2026-10-06-stacked-pull-requests-generally-available/).

GitHub's [stacked pull requests reference](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests) distinguishes the branch each PR targets from the branch whose rules apply:

* **Checks and reviews.** GitHub evaluates each layer against the trunk's required reviews, checks and `CODEOWNERS`. A `pull_request` workflow filtered to `main` runs for every layer in this example. The stack must have a linear history.
* **Auto-merge.** Selecting a layer includes that PR and every unmerged PR below it. Enable auto-merge on #302 and both #301 and #302 must meet the requirements before they can merge together. #303 isn't included. Select #303 to include all three.
* **Queue order and size.** GitHub queues the selected layers in dependency order and keeps them together as a unit. A merge group can exceed its configured maximum by up to 50% to fit the stack. If the stack won't fit within that allowance, GitHub moves it **intact to the next group**.
* **Removal.** Removing a layer also removes every layer above it. Removing #302 takes #303 out of the queue, but doesn't by itself remove #301. Removing #301 takes out both higher layers.

![Removing the bottom PR takes #301, #302 and #303 out of the queue. Independent PR #304 stays and needs a new build.](assets/case-08-stacked-prs.gif)

The animation separates the layers to show their dependencies. It doesn't imply that GitHub dispatches a separate queue build per layer. The Atlas simulator models independent PRs, not native stacks.

**"What if #2 is a fix for #1?"**

| Setup | Can #2 rescue a failing #1 in the queue? |
|---|---|
| Independent PRs, **Only merge non-failing** on | No. If #1 is evicted, CI tests #2 again without #1. |
| Independent PRs, setting off | Possibly. Both must qualify for entry. If the combined group passes, they can merge together even though #1's group failed. |
| Native stack with #2 above #1 | A higher layer can't waive #1's entry requirements or stay queued after #1 is removed. Fix #1 directly. |
| #2 branched from #1 but both target `main` independently | #2 may already include #1's commits. Inspect the diff before merging: removing #1 from the queue doesn't remove those commits from #2's branch. |

For a two-layer stack, start on #2 and use `gh stack down` to move to #1. Commit the fix there, then run `gh stack rebase --upstack` and `gh stack push` with the [GitHub CLI stack extension](https://docs.github.com/en/pull-requests/reference/stacked-prs-cli-commands). Alternatively, after updating the lower branch, use **Rebase stack** in the merge box. Check the resulting diffs and required checks before re-queuing.

---

## 11. Rollout playbook

Record the current branch rules and required checks before changing them. Start on a test repository or branch with matching workflow filters. Queue two compatible PRs, then try a controlled integration failure with strict checks on. Confirm that the first pair merges and the failing PR doesn't. Check that CI reports on the rebuilt group's new SHA.

```mermaid
gantt
  title Merge queue rollout (example)
  dateFormat  YYYY-MM-DD
  axisFormat  %d %b
  section Prepare
  Measure λ, T (p50/p99), flaky rate        :a1, 2027-01-04, 5d
  Add merge_group + gate job to required CI  :a2, after a1, 3d
  Queue test PRs in a test repository        :a3, after a2, 2d
  section Enable
  Enable queue on main (concurrency from §7) :b1, after a3, 1d
  Watch metrics daily, tune concurrency      :b2, after b1, 10d
  section Optimise
  Fix flaky tests and run key checks earlier :c1, after b1, 15d
  Set merge limits for deploy cadence         :c2, after b2, 3d
  Write jump-the-queue policy                 :c3, after b1, 2d
```

**Checklist**

- [ ] Every workflow that reports a required check listens for `merge_group` (or third-party CI builds `gh-readonly-queue/main/*`).
- [ ] Every required check reports on both events. If using `gate`, it rejects unexpected skips.
- [ ] The rule targets the intended branch. Classic branch protection uses an exact branch name.
- [ ] The runner pool can handle peak group builds, their parallel jobs and regular PR checks.
- [ ] Status check timeout ≈ p99 CI time + margin.
- [ ] The grouping strategy reflects whether every intermediate revision needs a passing result.
- [ ] Merge limits are agreed with whoever owns deploys.
- [ ] There's a written policy on who may jump the queue, and when.
- [ ] A dashboard of the §9 metrics exists, with an owner.
- [ ] Contributors know how to confirm admission, find a group build and read a removal reason.

If required checks stop reporting or a skipped test lets a group pass, pause new merge requests. Have a repository administrator restore the previous working checks and branch protections before resuming merges. Confirm that a failing test still blocks a test PR. Don't remove a required check simply to clear the backlog.

---

## 12. Pitfalls and troubleshooting

First check the PR's merge box and timeline. If the PR never entered the queue, investigate admission requirements. If it entered, use [the group SHA and CI run](#9-observability-seeing-the-queue-and-its-workflows) to distinguish a missing run from a failed, skipped or delayed job.

| Symptom | What to check | What to do next |
|---|---|---|
| **Merge when ready** enables auto-merge but the PR never enters | Which review or check is pending? Does the required workflow run only on `merge_group`? | Obtain missing approvals or restore the `pull_request` trigger. Confirm the queue link appears. |
| PRs time out with no group run | Check for `merge_group`, target branch filters and the external CI branch pattern. | Correct the trigger or filter. Queue a test PR and look for a run on the temporary ref. |
| CI passes but the queue waits for a check | Compare the required check name, reporting app and SHA with the result. | Report the expected check on the group SHA, not the PR head. Confirm the pending check clears. |
| Tests never ran but the gate passed | Inspect skipped jobs and conditions that read `github.event.pull_request` on a group run. | Require explicit success for mandatory jobs as in §6. Verify that an unexpected skip fails the gate. |
| A group run starts but hangs | Distinguish jobs waiting for runners from running jobs stuck on a step. | Restore runner capacity or fix the step. Set job `timeout-minutes` and allow time for the gate to report before the queue timeout. |
| Depth grows all day and drops overnight | Are build slots full, or are dispatched jobs waiting for runners? | Add slots only if runners are available. Otherwise shorten CI or add runner capacity. Compare peak depth and p90 afterward. |
| CI usage rises or groups repeatedly rebuild | Match discarded group SHAs to removals, flaky failures and jumps. | Fix recurring failures, run high-value tests earlier or limit jumps. Compare runner-minutes per merged PR. |
| The same PRs repeatedly conflict | Compare the failing combination with the PRs that passed separately. | Resolve the dependency, merge the shared change first and update the remaining PRs before re-queuing. |
| **Require merge queue** is unavailable | Check repository eligibility, permissions, ruleset scope and wildcard patterns such as `release/*`. | Use an exact branch protection rule or a repository ruleset targeting the intended branch. Check the merge box on an eligible PR. |

If the cause is still unclear, send the repository administrator or CI maintainer the PR link, target branch, group SHA, run URL, required check name, timestamps and timeline reason. Include what you tried and whether other PRs are affected. Remove sensitive data from logs first.

---

## 13. FAQ: resolving the usual ambiguities

| Question | Answer |
|---|---|
| Do the PR's own green checks count in the queue? | No. They only let the PR *enter* the queue. The same required checks must pass again on the merge group's SHA. |
| Is what lands exactly what was tested? | Required checks cover the combined changes. Don't assume the final SHA is identical or every intermediate revision passed independently. |
| Does the queue resolve conflicts? | No. It detects them and removes the PR. The author resolves them and re-queues. |
| Does a failure remove the PRs behind it? | Removing an independent PR invalidates later builds that include it. Those PRs normally stay queued. Removing a stack layer also removes layers above it. |
| Where does a re-queued PR go? | Normally to the back, unless someone uses the jump option. |
| I push a new commit to a queued PR. What happens? | Check the merge box for fresh checks or dismissed approvals. If the PR no longer meets the rules, resolve the missing requirements and check the timeline before re-queuing. |
| Build concurrency vs merge limits? | Concurrency = how many groups run CI at once. Merge limits = how many passed PRs are merged into the base per operation. Limits don't combine builds. |
| Can one PR be in two queues? | No. One base branch means one queue, with one entry. |
| Can I see or remove queue entries from the CLI? | `gh pr merge` can *add* a PR. Use the web UI or GraphQL to view or remove. |
| Who can do what? | Admins configure. Anyone with write access can queue PRs that meet the requirements. Admins can bypass if protection allows. Jump permission can be restricted. |
| Is a squash merge in a batch one commit or many? | Each PR keeps its own commit (squashed per PR). The batch is pushed to the base in one operation. |

---

## 14. References

* GitHub Docs: [Managing a merge queue](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue)
* GitHub Docs: [Merging a pull request with a merge queue](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/merging-a-pull-request-with-a-merge-queue)
* GitHub Docs: [Events that trigger workflows: `merge_group`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#merge_group) · [Troubleshooting required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)
* GitHub API: [Repository rulesets](https://docs.github.com/en/rest/repos/rules) · [GraphQL pull requests and merge queues](https://docs.github.com/en/graphql/reference/pulls)
* GitHub CLI: [`gh pr merge`](https://cli.github.com/manual/gh_pr_merge) · [`gh run list`](https://cli.github.com/manual/gh_run_list) · [`gh run watch`](https://cli.github.com/manual/gh_run_watch) · [`gh run view`](https://cli.github.com/manual/gh_run_view)
* GitHub Actions: [Checkout v7.0.1](https://github.com/actions/checkout/releases/tag/v7.0.1)
* GitHub Docs: [Webhook events and payloads](https://docs.github.com/en/webhooks/webhook-events-and-payloads)
* GitHub Docs: [Merging stacked pull requests](https://docs.github.com/pull-requests/how-tos/merge-and-close-pull-requests/merging-stacked-pull-requests) · [Stacked pull requests reference](https://docs.github.com/en/pull-requests/reference/stacked-pull-requests) · [Troubleshooting stacked pull requests](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-stacked-pull-requests)
* GitHub Changelog: [Pull request merge queue is now generally available](https://github.blog/changelog/2023-07-12-pull-request-merge-queue-is-now-generally-available/) (July 2023)
* GitHub Changelog: [Merge queue public beta: API support](https://github.blog/changelog/2023-04-19-pull-request-merge-queue-public-beta-api-support-and-recent-fixes/) (April 2023)

---

## Appendix A: simulation model

[`tools/sim.py`](https://github.com/igwejk/merge-queues-no-fluff/blob/main/tools/sim.py) advances the queue one minute at a time. [`tools/charts.py`](https://github.com/igwejk/merge-queues-no-fluff/blob/main/tools/charts.py) supplies the Atlas parameters, which differ from the simulator's defaults. Each comparison averages the metrics from seeds 1, 2 and 3, with 15 days of arrivals per run. Percentiles are averages of per-run percentiles, not percentiles of pooled observations.

| Aspect | Model |
|---|---|
| Arrivals | Four independent trials per working minute, each with probability `15 / 240`. This approximates Poisson arrivals but allows at most four new PRs per minute. The charts label working hours 08:00–18:00. |
| Merge group | `base + every entry ahead + this entry`, built when a concurrency slot is free, in queue order |
| Build duration | Normal(45, 5) min, floored at 25. Optional hang: +120 min with probability `p_stall` |
| Failure | A group fails if any PR in it is broken (`p_bad`, per PR), a flaky test fires (`p_flake`, per build), or the duration exceeds the timeout |
| Failed first entry | Strict mode evicts it. Lenient mode inspects started builds in order up to the maximum batch size, waiting for unfinished results. It merges through the first pass or evicts if no candidate remains. |
| Passing first entry | Merge consecutive passing entries, up to the maximum, when the minimum is reached or the first entry's wait expires. The simulator starts this timer when the entry passes. The lenient failed-entry path doesn't apply the minimum. |
| Jump | With probability `p_jump`, a new arrival moves ahead of a nonempty queue and invalidates all existing builds. |
| Retry | A broken PR returns fixed after 60–150 minutes. Other evicted PRs return after 15–45 minutes. Retries join the back with a new entry ID. |
| Stop condition | After arrivals stop, pending retries and queued work can continue for up to one more day. The queue need not drain. Daily counts use the original 15 days as the denominator. |
| Outside the model | PR review and test time, runner scheduling, individual shards, native stacks, actual Git conflicts, deployments and post-merge incidents |

`wait_p50` and `wait_p90` measure the final enqueue attempt through merge. The simulator also tracks time since first admission, but the [saved summaries](assets/simulation-results.json) don't include those lead times. `builds_per_pr` divides all starts by completed PRs. `wasted_pct` divides recorded time on evictions and discarded builds by all recorded build time. `depth_max` samples queue depth during working hours.

The depth and timeline charts use day three of separate four-day runs with seeds 7 and 13, respectively. The capacity and failure-position charts use arithmetic, and the settings matrix is qualitative. [`tools/gifs.py`](https://github.com/igwejk/merge-queues-no-fluff/blob/main/tools/gifs.py) scripts the animations independently of the simulator. To regenerate the assets from the repository root, follow the [local setup instructions](https://github.com/igwejk/merge-queues-no-fluff#build-locally) and run `python tools/build_assets.py`. The Mermaid diagrams live in the Markdown itself.
