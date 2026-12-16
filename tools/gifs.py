"""Storyboards for every animated GIF in the paper."""
from anim import build, pc

def R(pr, group, st, p=0, **kw):
    d = dict(pr=pr, group=group, st=st, p=p); d.update(kw); return d

def Q(branch, main, rows, conc=None, **kw):
    q = dict(branch=branch, main=main, rows=rows)
    if conc is not None: q['conc'] = conc
    q.update(kw); return q

def S(cap, *qs, clock=None):
    return dict(cap=cap, queues=list(qs), clock=clock)

BASE = (87, 96, 106)

# ---------------------------------------------------------------- concepts
def concepts():
    C0 = ("C0", BASE)
    m = lambda *p: [C0] + [(f"#{x}", pc(x)) for x in p]
    g = lambda *p: ["main@C0", *p]
    b = "main"
    build("concept-01-queue-operates", "How a merge queue operates (FIFO + speculative groups)", [
        S("main is at commit C0 and its merge queue is empty. Only PRs that already meet the branch's requirements (reviews and PR checks) can be queued.", Q(b, m(), [], 4)),
        S("#1 is queued. GitHub creates temporary branch gh-readonly-queue/main/pr-1-… = main + #1 and sends a merge_group (checks_requested) event to CI.", Q(b, m(), [R(1, g(1), 'run', 0)], 4)),
        S("#2 is queued. Its group is stacked on #1: main + #1 + #2. CI starts right away and doesn't wait for #1 to finish (speculative testing).", Q(b, m(), [R(1, g(1), 'run', .35), R(2, g(1, 2), 'run', 0)], 4)),
        S("#3 is queued: main + #1 + #2 + #3. Three groups now run CI in parallel, each building on everything ahead of it.", Q(b, m(), [R(1, g(1), 'run', .7), R(2, g(1, 2), 'run', .35), R(3, g(1, 2, 3), 'run', 0)], 4)),
        S("#1's group passes, so GitHub merges it with the configured method. #2's group isn't rebuilt: it already tested exactly 'new main + #2'.", Q(b, m(1), [R(1, g(1), 'merged', 1, fade=True), R(2, g(1, 2), 'run', .7), R(3, g(1, 2, 3), 'run', .35)], 4)),
        S("#2 passes and merges. By default, the queue merges PRs in the order they joined.", Q(b, m(1, 2), [R(2, g(1, 2), 'merged', 1, fade=True), R(3, g(1, 2, 3), 'run', .8)], 4)),
        S("#3 merges. CI tested the combined changes, and nobody had to click 'Update branch'.", Q(b, m(1, 2, 3), [R(3, g(1, 2, 3), 'merged', 1, fade=True)], 4)),
    ])
    build("concept-02-build-concurrency", "Build concurrency: CI slots inside one queue", [
        S("Build concurrency = 2: at most 2 merge groups run CI at once. Four PRs are queued.", Q(b, m(), [R(1, g(1), 'run', 0), R(2, g(1, 2), 'run', 0), R(3, g(1, 2, 3), 'slot'), R(4, g(1, 2, 3, 4), 'slot')], 2)),
        S("#3 and #4 keep their place in line, but no merge_group event has been sent for them yet.", Q(b, m(), [R(1, g(1), 'run', .6), R(2, g(1, 2), 'run', .45), R(3, g(1, 2, 3), 'slot'), R(4, g(1, 2, 3, 4), 'slot')], 2)),
        S("#1 merges and frees a slot, so #3's group is sent to CI.", Q(b, m(1), [R(2, g(1, 2), 'run', .9), R(3, g(1, 2, 3), 'run', 0), R(4, g(1, 2, 3, 4), 'slot')], 2)),
        S("#2 merges, so #4 gets the slot. Concurrency limits parallel CI. It never changes order or what a group contains.", Q(b, m(1, 2), [R(3, g(1, 2, 3), 'run', .5), R(4, g(1, 2, 3, 4), 'run', 0)], 2)),
        S("More concurrency can reduce waiting if runners are available. Removing a PR near the front can then discard more work.", Q(b, m(1, 2, 3, 4), [R(3, g(1, 2, 3), 'merged', 1, fade=True), R(4, g(1, 2, 3, 4), 'merged', 1, fade=True)], 2)),
    ])
    RM = [("R0", BASE)]
    rq = lambda rows, main=RM: Q("release/2.0", main, rows, 2, rh=46)
    mq = lambda rows, main=None: Q("main", main or m(), rows, 3, rh=46)
    build("concept-03-multiple-queues", "One queue per branch, and one queue entry per PR", [
        S("Every branch that requires a merge queue has its own independent queue, with its own settings, CI slots and FIFO order.", mq([]), rq([])),
        S("PR #7 targets main, so it can only enter main's queue. A PR has exactly one base branch, so it has exactly one queue.", mq([R(7, g(7), 'run', 0)]), rq([])),
        S("Need the fix on release/2.0 too? That's a separate PR (#8, a cherry-pick) with its own queue entry and its own CI.", mq([R(7, g(7), 'run', .4)]), rq([R(8, ["rel@R0", 8], 'run', 0)])),
        S("#7 is still ONE queue entry, but its changes are inside every merge group behind it (highlighted). If #7 fails, all of those groups are rebuilt.", mq([R(7, g(7), 'run', .7, glow=[7]), R(9, g(7, 9), 'run', .2, glow=[7]), R(10, g(7, 9, 10), 'run', 0, glow=[7])]), rq([R(8, ["rel@R0", 8], 'run', .5)])),
        S("The queues don't block each other. #8 can land on release/2.0 before or after #7 lands on main. They only share runner capacity.", mq([R(7, g(7), 'merged', 1, fade=True), R(9, g(7, 9), 'run', .6), R(10, g(7, 9, 10), 'run', .4)], main=m(7)), rq([R(8, ["rel@R0", 8], 'merged', 1, fade=True)], main=RM + [("#8", pc(8))])),
    ])

# ---------------------------------------------------------------- case study
CONF = "concurrency 24 · merge limits 3/8/10 min"
H = 640

def case():
    M0 = ("a1f", BASE)
    m = lambda *p: [M0] + [(f"#{x}", pc(x)) for x in p]
    g = lambda *p: ["main", *p]
    b = "main"
    six = [201, 202, 203, 204, 205, 206]
    def run(p, done=()):
        return [R(x, g(*six[:i + 1]), 'run', pi) for i, (x, pi) in enumerate(zip(six, p)) if x not in done]

    build("case-01-happy-path", "Atlas case study · Happy path with merge limits", [
        S("09:00–09:06. Six approved PRs are queued. With 24 CI slots free, a merge group is built for each one right away, each on top of the ones ahead.", Q(b, m(), run([.0] * 6), CONF), clock="09:06"),
        S("CI (45 min, 16 shards) is running for all six groups at once. Nobody is rebasing or babysitting.", Q(b, m(), run([.6, .55, .5, .45, .4, .35]), CONF), clock="09:33"),
        S("09:46: #201's group passes. Minimum merge size is 3, so the queue holds it (for up to 10 minutes) and waits for more to pass.", Q(b, m(), [R(201, g(201), 'batch', 1)] + run([1, .96, .92, .88, .84, .8])[1:], CONF), clock="09:46"),
        S("09:49: #202 and #203 pass. That makes 3 contiguous passed entries, so they land as one batch: one push to main and one staging deploy.", Q(b, m(201, 202, 203), [R(201, g(201), 'merged', 1, fade=True), R(202, g(201, 202), 'merged', 1, fade=True), R(203, g(201, 202, 203), 'merged', 1, fade=True)] + run([1, 1, 1, .95, .92, .9])[3:], CONF), clock="09:49"),
        S("09:52–09:55: #204 and #205 pass and wait for a third. Their groups are still valid because they were built on top of #201–#203.", Q(b, m(201, 202, 203), [R(204, g(*six[:4]), 'batch', 1), R(205, g(*six[:5]), 'batch', 1), R(206, g(*six), 'run', .97)], CONF), clock="09:55"),
        S("09:56: #206 passes and batch 2 (#204–#206) lands. Six PRs landed in about 50 minutes with 6 builds, 2 deploys, 0 rebuilds, and main never went red.", Q(b, m(*six), [R(x, g(*six[:i + 4]), 'merged', 1, fade=True) for i, x in enumerate(six[3:])], CONF), clock="09:56"),
    ], H=H)

    build("case-02-first-fails", "Atlas case study · CI fails for the FIRST PR", [
        S("With 'Only merge non-failing PRs' on, each group must pass. This time #201 breaks an integration test against the latest main.", Q(b, m(), run([.5, .45, .4, .35, .3, .25]), CONF), clock="09:30"),
        S("09:46: #201's group fails, so #201 is removed and the reason is posted on its timeline. Every group behind it contained #201, so all 5 of those builds are discarded.", Q(b, m(), [R(201, g(201), 'removed', 1, hl=(207, 34, 46))] + [R(x, g(*six[:i + 2]), 'discard', .9 - i * .04, fade=True) for i, x in enumerate(six[1:])], CONF), clock="09:46"),
        S("The queue rebuilds #202–#206 without #201: main+#202, main+#202+#203, … They start CI again from scratch.", Q(b, m(), [R(x, g(*six[1:i + 2]), 'run', 0, hl=(154, 103, 0)) for i, x in enumerate(six[1:])], CONF), clock="09:46"),
        S("10:31–10:36: the rebuilt groups pass and land in two batches. Cost: 5 wasted builds (≈ 5 × 40 min × 16 shards) and about 45 extra minutes for everyone behind #201.", Q(b, m(*six[1:]), [R(x, g(*six[1:i + 2]), 'merged', 1, fade=True) for i, x in enumerate(six[1:])], CONF), clock="10:36"),
        S("A failure at the HEAD is the most expensive case: everything in flight behind it is rebuilt. The author fixes #201 and re-queues it at the back.", Q(b, m(*six[1:]), [R(201, ["main", 201], 'queued', lab="re-queued at the back")], CONF), clock="11:20"),
    ], H=H)

    build("case-03-middle-fails", "Atlas case study · CI fails for a MIDDLE PR", [
        S("Each group must pass. #203 calls calculateFee(), which #201 renamed. Both PRs passed their own checks before joining the queue.", Q(b, m(), run([.5, .45, .4, .35, .3, .25]), CONF), clock="09:30"),
        S("09:46–09:48: #201 and #202 pass (awaiting batch). #203's group fails. #204–#206 contained #203, so those 3 builds are discarded.", Q(b, m(), [R(201, g(201), 'batch', 1), R(202, g(201, 202), 'batch', 1), R(203, g(201, 202, 203), 'removed', 1, hl=(207, 34, 46))] + [R(x, g(*six[:i + 4]), 'discard', .9, fade=True) for i, x in enumerate(six[3:])], CONF), clock="09:48"),
        S("Entries AHEAD of the failure are untouched. Entries BEHIND are rebuilt as main+#201+#202+#204, … without #203.", Q(b, m(), [R(201, g(201), 'batch', 1), R(202, g(201, 202), 'batch', 1)] + [R(x, g(201, 202, *six[3:i + 4]), 'run', 0, hl=(154, 103, 0)) for i, x in enumerate(six[3:])], CONF), clock="09:48"),
        S("09:56: the 10-minute wait for a third PR expires, so #201 and #202 land as a batch of 2 instead of blocking.", Q(b, m(201, 202), [R(201, g(201), 'merged', 1, fade=True), R(202, g(201, 202), 'merged', 1, fade=True)] + [R(x, g(201, 202, *six[3:i + 4]), 'run', .2) for i, x in enumerate(six[3:])], CONF), clock="09:56"),
        S("10:33: #204–#206 pass and land together. A failure in the middle costs only the builds behind it. #203 never reached main.", Q(b, m(201, 202, 204, 205, 206), [R(x, g(201, 202, *six[3:i + 4]), 'merged', 1, fade=True) for i, x in enumerate(six[3:])], CONF), clock="10:33"),
    ], H=H)

    build("case-04-last-fails", "Atlas case study · CI fails for the LAST PR", [
        S("Each group must pass. #206, the last PR, breaks a snapshot test when combined with #201–#205.", Q(b, m(), run([.5, .45, .4, .35, .3, .25]), CONF), clock="09:30"),
        S("09:49: #201–#203 pass and land as batch 1, exactly like the happy path.", Q(b, m(201, 202, 203), [R(x, g(*six[:i + 1]), 'merged', 1, fade=True) for i, x in enumerate(six[:3])] + run([1, 1, 1, .95, .92, .9])[3:], CONF), clock="09:49"),
        S("09:55: #204 and #205 pass. #206's group fails, so #206 is removed. Nothing is behind it, so there's nothing to rebuild: 0 wasted builds besides its own.", Q(b, m(201, 202, 203), [R(204, g(*six[:4]), 'batch', 1), R(205, g(*six[:5]), 'batch', 1), R(206, g(*six), 'removed', 1, hl=(207, 34, 46))], CONF), clock="09:55"),
        S("10:05: no third PR passes within the 10-minute wait, so #204 and #205 land as a batch of 2. The tail failure cost one build and 10 minutes of batching delay.", Q(b, m(*six[:5]), [R(204, g(*six[:4]), 'merged', 1, fade=True), R(205, g(*six[:5]), 'merged', 1, fade=True)], CONF), clock="10:05"),
    ], H=H)

    build("case-05-flaky-non-failing-off", "Atlas case study · Flaky test with 'Only merge non-failing PRs' OFF", [
        S("Atlas turned 'Only merge non-failing PRs' OFF. #202's group hits a flaky test; #202's code is fine.", Q(b, m(), run([.9, .85, .8, .75])[:4], CONF), clock="09:40"),
        S("09:47: #202's group fails. With the setting OFF, the queue doesn't evict #202 yet, because a later group that contains #202 may still pass.", Q(b, m(), [R(201, g(201), 'batch', 1), R(202, g(201, 202), 'fail', 1, lab="✘ failed (flaky)", hl=(154, 103, 0)), R(203, g(201, 202, 203), 'run', .97), R(204, g(201, 202, 203, 204), 'run', .9)], CONF), clock="09:47"),
        S("09:49: #203's group (main+#201+#202+#203) passes. That proves the combined code, so #201, #202 and #203 land together. No rebuilds.", Q(b, m(201, 202, 203), [R(201, g(201), 'merged', 1, fade=True), R(202, g(201, 202), 'merged', 1, fade=True, lab="✔ merged with #203"), R(203, g(201, 202, 203), 'merged', 1, fade=True), R(204, g(201, 202, 203, 204), 'run', .95)], CONF), clock="09:49"),
        S("With the setting ON, #202 would be evicted and #203–#204 rebuilt (about 45 minutes lost). OFF trades strict per-PR attribution for resilience against flaky tests.", Q(b, m(), [R(201, g(201), 'batch', 1), R(202, g(201, 202), 'removed', 1, hl=(207, 34, 46)), R(203, g(201, 203), 'run', 0, lab="↻ rebuilt", hl=(154, 103, 0)), R(204, g(201, 203, 204), 'run', 0, lab="↻ rebuilt", hl=(154, 103, 0))], CONF, title="Same moment if the setting were ON"), clock="09:49"),
    ], H=H)

    build("case-06-jump-the-queue", "Atlas case study · Jumping the queue with a hotfix", [
        S("10:20. Six PRs are mid-build (about 25 minutes of CI spent on each). Production is paging: hotfix #207 is ready.", Q(b, m(), run([.55, .5, .45, .4, .35, .3]), CONF), clock="10:20"),
        S("An admin (or someone granted the permission) queues #207 with 'jump to the top'. The commit graph breaks: every in-flight group now has the wrong base.", Q(b, m(), [R(207, g(207), 'run', 0, hl=(154, 103, 0))] + [R(x, g(*six[:i + 1]), 'discard', .55 - i * .05, fade=True) for i, x in enumerate(six)], CONF), clock="10:21"),
        S("All six groups are rebuilt on top of #207: main+#207+#201, … That throws away about 6 × 25 min × 16 shards of CI.", Q(b, m(), [R(207, g(207), 'run', .05)] + [R(x, g(207, *six[:i + 1]), 'run', 0, lab="↻ full rebuild", hl=(154, 103, 0)) for i, x in enumerate(six)], CONF), clock="10:22"),
        S("11:06: the hotfix and the six rebuilt PRs merge. In the Atlas simulation, raising the jump rate from 0% to 5% doubled the median wait from 66 to 132 minutes.", Q(b, m(207, *six), [R(207, g(207), 'merged', 1, fade=True)] + [R(x, g(207, *six[:i + 1]), 'merged', 1, fade=True) for i, x in enumerate(six)], CONF), clock="11:06"),
    ], H=H + 40)

    build("case-07-timeout", "Atlas case study · A stuck build hits the status check timeout", [
        S("With 'Only merge non-failing PRs' on, each group must pass. The runner testing #202 stops responding during a network request.", Q(b, m(), run([.7, .6, .55, .5])[:4], CONF), clock="09:35"),
        S("#201 passes. #202 reports nothing. The queue can't see 'hung', it only sees 'no result yet'.", Q(b, m(), [R(201, g(201), 'batch', 1), R(202, g(201, 202), 'pending', .75, lab="no result yet…"), R(203, g(201, 202, 203), 'batch', 1), R(204, g(201, 202, 203, 204), 'batch', 1)], CONF), clock="09:55"),
        S("10:00: the 60-minute status check timeout expires. #202 is removed as failed, and #203 and #204 are rebuilt without it. #201's 10-minute batch wait has already expired, so it lands alone.", Q(b, m(201), [R(201, g(201), 'merged', 1, fade=True), R(202, g(201, 202), 'timeout', .75, lab="⏱ timed out → removed", hl=(207, 34, 46)), R(203, g(201, 203), 'run', 0, lab="↻ rebuilt", hl=(154, 103, 0)), R(204, g(201, 203, 204), 'run', 0, lab="↻ rebuilt", hl=(154, 103, 0))], CONF), clock="10:00"),
        S("Set the timeout just above your p99 build time. Too long and a hung runner stalls everything behind it; too short and slow-but-healthy builds get evicted.", Q(b, m(201, 203, 204), [R(203, g(201, 203), 'merged', 1, fade=True), R(204, g(201, 203, 204), 'merged', 1, fade=True)], CONF), clock="10:46"),
    ], H=H)

    build("case-08-stacked-prs", "Atlas case study · A stack in the queue", [
        S("Stack #301 ← #302 ← #303 (each layer targets the one below; the stack's trunk is main) plus an independent PR #304. The whole stack is queued in order.", Q(b, m(), [R(301, g(301), 'run', .3), R(302, g(301, 302), 'run', .3), R(303, g(301, 302, 303), 'run', .3), R(304, g(301, 302, 303, 304), 'run', .2)], CONF), clock="09:20"),
        S("#301 (bottom layer) fails. Stacks stay together: #302 and #303 are removed too, because they sit above it, even though #303 contains a fix.", Q(b, m(), [R(301, g(301), 'removed', 1, hl=(207, 34, 46)), R(302, g(301, 302), 'removed', .9, lab="✘ removed (above #301)", hl=(207, 34, 46)), R(303, g(301, 302, 303), 'removed', .9, lab="✘ removed (above #301)", hl=(207, 34, 46)), R(304, g(301, 302, 303, 304), 'discard', .8, fade=True)], CONF), clock="09:45"),
        S("#304 is independent, so it stays queued and is rebuilt as main+#304. The fix belongs in #301 itself: commit to the bottom layer, rebase the layers above, re-queue the stack.", Q(b, m(), [R(304, g(304), 'run', 0, hl=(154, 103, 0), lab="↻ rebuilt")], CONF), clock="09:46"),
        S("The fixed stack is queued again. The queue may stretch a batch up to 50% beyond the max merge size to keep a stack together; #301–#303 land together.", Q(b, m(304, 301, 302, 303), [R(301, ["main", 304, 301], 'merged', 1, fade=True), R(302, ["main", 304, 301, 302], 'merged', 1, fade=True), R(303, ["main", 304, 301, 302, 303], 'merged', 1, fade=True)], CONF), clock="11:10"),
    ], H=H)

if __name__ == "__main__":
    concepts(); case()
