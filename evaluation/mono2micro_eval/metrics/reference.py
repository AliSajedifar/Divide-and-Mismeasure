from collections import Counter
from ..contracts import outcome, require
from .cohesion import choose

def reference(predicted, labels):
    require(predicted.keys() == labels.keys(), "REFERENCE_POPULATION_MISMATCH")
    contingency = Counter((labels[e], predicted[e]) for e in labels)
    rp = sum(choose(n) for n in Counter(labels.values()).values())
    pp = sum(choose(n) for n in Counter(predicted.values()).values())
    tp = sum(choose(n) for n in contingency.values()); c = choose(len(labels))
    fp, fn = pp - tp, rp - tp; tn = c - tp - fp - fn
    support = dict(n=len(labels), TP=tp, FP=fp, FN=fn, TN=tn, C=c, Rpos=rp, Ppos=pp)
    require(min(tp, fp, fn, tn) >= 0 and tp + fp + fn + tn == c, "INVALID_CONTINGENCY")
    num = 2 * (tp*c - rp*pp); den = (rp+pp)*c - 2*rp*pp
    if len(labels) < 2: ari = outcome("UNDEFINED", "FEWER_THAN_TWO_MAPPED_ENTITIES", support=support)
    elif den: ari = outcome(value=num / den, support=support)
    else:
        require(fp == fn == 0, "INVALID_ZERO_ARI_DENOMINATOR")
        ari = outcome(value=1.0, support=support)
    result = {"ARI": ari}
    for component, numerator, denominator in (("precision", tp, pp), ("recall", tp, rp), ("f1", 2*tp, pp+rp)):
        reason = {'precision': 'NO_PREDICTED_POSITIVE_PAIRS', 'recall': 'NO_REFERENCE_POSITIVE_PAIRS', 'f1': 'NO_POSITIVE_PAIRS'}[component]
        result[component] = outcome(value=numerator/denominator, support=support) if denominator else outcome("UNDEFINED", reason, support=support)
    return result
