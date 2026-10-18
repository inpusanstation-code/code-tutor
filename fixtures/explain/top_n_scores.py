def top_n(scores, n):
    if n <= 0:
        return []
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    result = []
    for name, score in ranked[:n]:
        result.append(name)
    return result
