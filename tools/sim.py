"""One-minute time-step model of a GitHub merge queue.

Assumptions (see the paper's appendix):
* Four independent trials per minute approximate Poisson arrivals at `lam`
  PRs/hour during `hours` working hours per day. CI continues overnight.
* Each queue entry gets its own merge group = base + every entry ahead + itself.
* A group fails if any PR in it is genuinely broken (`p_bad`) or a flaky test
  fires (`p_flake`, per build) or it exceeds the status-check timeout.
* Results are acted upon in queue order (head first).
* Strict mode ("Only merge non-failing PRs" ON): a failed head is evicted and
  every group behind it is discarded and rebuilt.
* Lenient mode (OFF): a failed head may merge if a later group (within the
  max merge size) that contains it passes.
* For a passing head, merge when `mn` consecutive entries have passed or
  `wait` minutes have elapsed since it passed. Merge at most `mx` at once.
* Jump: with probability `p_jump` an arriving PR jumps to the head, which
  invalidates every in-flight group.
* Evicted PRs are fixed and re-queued (broken: 60-150 min, otherwise: 15-45 min).
* Wait starts at the last enqueue; lead time starts at the first. Both count
  only merged PRs. The simulation stops at most a day after arrivals end.
"""
import random, statistics as stt, json
class E:
    __slots__=('pr','bad','enq','b','ready','attempt','orig')
    def __init__(s,pr,bad,t,orig,attempt=1): s.pr=pr;s.bad=bad;s.enq=t;s.b=None;s.ready=None;s.orig=orig;s.attempt=attempt
def sim(C=20,T=45,Tsd=5,lam=15,hours=10,days=20,p_bad=0.05,p_flake=0.03,strict=True,mn=1,mx=10,wait=0,timeout=90,p_stall=0.0,p_jump=0.0,seed=1,trace=False):
    R=random.Random(seed); q=[]; t=0; prn=0
    st=dict(builds=0,build_min=0.0,wasted_min=0.0,wasted_builds=0,evict=0,evict_bad=0,evict_flake=0,merges=0,merged=0,jumps=0)
    series=[];waits=[];leads=[];depth=[];batch=[];pending=[];log=[]
    origin={}
    def dur():
        d=max(25,R.gauss(T,Tsd))
        if R.random()<p_stall: d+=120
        return d
    def start(i):
        e=q[i]; comp=[x for x in q[:i+1]]
        fail=any(x.bad for x in comp) or R.random()<p_flake
        flake=not any(x.bad for x in comp)
        d=dur(); res='fail' if fail else 'pass'
        if d>timeout: d=timeout; res='fail'; flake=True
        e.b=dict(s=t,e=t+d,res=res,done=False,flake=flake and fail,comp=[x.pr for x in comp])
        st['builds']+=1
    def invalidate(frm):
        for x in q[frm:]:
            if x.b:
                used=min(t,x.b['e'])-x.b['s']; st['wasted_min']+=used; st['build_min']+=used; st['wasted_builds']+=1
                if trace: log.append(dict(k='discard',pr=x.pr,orig=x.orig,enq=x.enq,s=x.b['s'],e=min(t,x.b['e'])))
            x.b=None; x.ready=None
    def evict(i,reason):
        x=q[i]; used=min(t,x.b['e'])-x.b['s']; st['build_min']+=used; st['wasted_min']+=used; st['wasted_builds']+=1
        if trace: log.append(dict(k='fail',pr=x.pr,orig=x.orig,enq=x.enq,s=x.b['s'],e=min(t,x.b['e']),flake=not x.bad))
        st['evict']+=1
        if x.bad: st['evict_bad']+=1; delay=R.uniform(60,150)
        else: st['evict_flake']+=1; delay=R.uniform(15,45)
        q.pop(i); invalidate(i)
        pending.append((t+delay,x.orig,x.attempt+1))
    total_min=days*24*60
    while t<total_min or q or pending:
        if t>total_min+24*60: break
        day_min=t%(24*60)
        # arrivals
        if t<total_min and day_min<hours*60:
            k=0; p=lam/60.0
            # poisson via bernoulli splits
            for _ in range(4):
                if R.random()<p/4: k+=1
            for _ in range(k):
                prn+=1; e=E(prn,R.random()<p_bad,t,prn); origin[prn]=t
                if R.random()<p_jump and q:
                    st['jumps']+=1; invalidate(0); q.insert(0,e)
                else: q.append(e)
        for (rt,o,a) in [p for p in pending if p[0]<=t]:
            pending.remove((rt,o,a)); prn+=1; q.append(E(prn,False,t,o,a))
        # completions
        for x in q:
            if x.b and not x.b['done'] and x.b['e']<=t:
                x.b['done']=True
                if x.b['res']=='pass': x.ready=t
        # head resolution
        while q and q[0].b and q[0].b['done']:
            h=q[0]
            if h.b['res']=='fail':
                if strict: evict(0,'fail'); continue
                # lenient: look for later passing group
                act=None
                for j in range(1,min(len(q),mx)):
                    bj=q[j].b
                    if bj is None: act='evict';break
                    if not bj['done']: act='wait';break
                    if bj['res']=='pass': act=('merge',j);break
                else: act='evict'
                if act=='wait': break
                if act=='evict': evict(0,'fail'); continue
                j=act[1]; n=j+1
            else:
                k=0
                while k<len(q) and q[k].b and q[k].b['done'] and q[k].b['res']=='pass': k+=1
                if k<len(q) and q[k].b and q[k].b['done'] and q[k].b['res']=='fail' and k>0:
                    pass
                if k>=mn or (t-h.ready)>=wait: n=min(k,mx)
                else: break
            # merge first n
            for x in q[:n]:
                st['build_min']+=x.b['e']-x.b['s']; waits.append(t-x.enq); leads.append(t-origin[x.orig])
                if trace: log.append(dict(k='merged',pr=x.pr,orig=x.orig,enq=x.enq,s=x.b['s'],e=x.b['e'],m=t))
            st['merges']+=1; st['merged']+=n; batch.append(n)
            del q[:n]
        # start builds
        running=sum(1 for x in q if x.b and not x.b['done'])
        for i,x in enumerate(q):
            if running>=C: break
            if x.b is None: start(i); running+=1
        if day_min<hours*60: depth.append(len(q))
        if trace: series.append((t,len(q),sum(1 for x in q if x.b and not x.b['done'])))
        t+=1
    P=lambda a,p: sorted(a)[int(p*(len(a)-1))] if a else 0
    out=dict(C=C,T=T,merged_per_day=st['merged']/days,deploys_per_day=st['merges']/days,
        wait_p50=P(waits,.5),wait_p90=P(waits,.9),lead_p50=P(leads,.5),lead_p90=P(leads,.9),
        builds_per_pr=st['builds']/max(1,st['merged']),wasted_pct=100*st['wasted_min']/max(1,st['build_min']),
        evict_per_day=st['evict']/days,evict_flake_per_day=st['evict_flake']/days,avg_batch=sum(batch)/max(1,len(batch)),
        depth_avg=sum(depth)/max(1,len(depth)),depth_max=max(depth) if depth else 0,jumps=st['jumps'])
    if trace: out['log']=log; out['series']=series
    return out
if __name__=='__main__':
    print(json.dumps(sim(),indent=1))
