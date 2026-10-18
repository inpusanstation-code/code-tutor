def top_words(text, k):
    counts = {}
    for w in text.split():
        counts[w] = counts.get(w, 0) + 1
    items = sorted(counts.items(), key=lambda x: -x[1])
    return [w for w, _ in items[:k]]
