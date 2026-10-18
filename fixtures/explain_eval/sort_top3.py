def top3(scores):
    ordered = sorted(scores, reverse=True)
    return ordered[:3]
