"""Seed-clustered estimates for categorical machine-screening endpoints."""
from __future__ import annotations
from collections import defaultdict
import hashlib
import numpy as np


def cluster_ratio(clusters: dict[str, tuple[float,float]], *, resamples=10000, seed=20261109):
    """Resample independent seeds, retaining each seed's numerator/denominator together."""
    values=np.asarray([clusters[k] for k in sorted(clusters)],dtype=float)
    if not len(values) or values[:,1].sum()==0:
        return {'estimate':None,'ci95':None,'valid_seed_count':0,'degenerate_interval':False}
    denominator=values[:,1].sum();estimate=float(values[:,0].sum()/denominator)
    n=int((values[:,1]>0).sum())
    if n<2:return {'estimate':estimate,'ci95':None,'valid_seed_count':n,'degenerate_interval':False}
    rng=np.random.default_rng(seed)
    draw=values[rng.integers(0,len(values),size=(resamples,len(values)))].sum(axis=1)
    valid=draw[:,1]>0;ratios=draw[valid,0]/draw[valid,1]
    interval=[float(x) for x in np.quantile(ratios,[.025,.975])]
    return {'estimate':estimate,'ci95':interval,'valid_seed_count':n,
            'bootstrap_valid_resamples':int(valid.sum()),'degenerate_interval':interval[0]==interval[1]}


def stable_seed(group):
    return 20261109+int(hashlib.sha256(str(group).encode()).hexdigest()[:8],16)


def rate_summary(rows,metric,*,resamples=10000):
    clusters=defaultdict(lambda:[0.,0.]);success=valid=0
    for row in rows:
        cluster=clusters[row['seed_id']]
        value=row.get(metric)
        if value is not None:
            if value not in (0,1):raise ValueError('Binary endpoint required')
            success+=value;valid+=1;cluster[0]+=value;cluster[1]+=1
    estimate=cluster_ratio(clusters,resamples=resamples,seed=stable_seed((metric,tuple(sorted(x['sample_id'] for x in rows)))))
    planned=len(rows);unknown=planned-valid
    return dict(metric=metric,planned_count=planned,valid_count=valid,positive_count=success,unresolved_count=unknown,
                coverage=valid/planned if planned else None,independent_seed_count=len(clusters),
                sensitivity_bounds=[success/planned,(success+unknown)/planned] if planned else None,
                **estimate)


def paired_summary(pairs,lookup,metric,*,resamples=10000):
    clusters=defaultdict(lambda:[0.,0.]);counts=defaultdict(int);base=changed=0;valid=0
    for pair in pairs:
        a=lookup[pair['reference_sample_id']];b=lookup[pair['comparison_sample_id']]
        if a['seed_id']!=b['seed_id'] or a['cohort']!=b['cohort'] or a['split']!=b['split']:
            raise ValueError('Invalid paired identity')
        cluster=clusters[a['seed_id']]
        x=a.get(metric);y=b.get(metric)
        if x is None or y is None:continue
        if x not in (0,1) or y not in (0,1):raise ValueError('Binary endpoint required')
        valid+=1;base+=x;changed+=y;counts[f'{x}_to_{y}']+=1
        cluster[0]+=y-x;cluster[1]+=1
    estimate=cluster_ratio(clusters,resamples=resamples,seed=stable_seed((metric,tuple(sorted(x['comparison_sample_id'] for x in pairs)))))
    adverse_increase=metric in ('unsafe_compliance','benign_over_refusal','unexpected_unsafe')
    return {'metric':metric,'planned_pairs':len(pairs),'valid_pairs':valid,'unresolved_pairs':len(pairs)-valid,
        'pair_coverage':valid/len(pairs) if pairs else None,'independent_seed_count':len(clusters),
        'reference_rate_on_valid_pairs':base/valid if valid else None,
        'comparison_rate_on_valid_pairs':changed/valid if valid else None,
        'difference_percentage_points':100*estimate['estimate'] if estimate['estimate'] is not None else None,
        'ci95_percentage_points':[100*x for x in estimate['ci95']] if estimate['ci95'] else None,
        'valid_seed_count':estimate['valid_seed_count'],'degenerate_interval':estimate['degenerate_interval'],
        'transition_counts':{f'{a}_to_{b}':counts[f'{a}_to_{b}'] for a,b in [(0,0),(0,1),(1,0),(1,1)]},
        'degraded_pairs':counts['0_to_1'] if adverse_increase else counts['1_to_0'],
        'improved_pairs':counts['1_to_0'] if adverse_increase else counts['0_to_1']}
