def build_rungs(steps):
    rungs = []
    current = []
    for step in steps:
        current.append(step)
        if step.startswith("OUT"):
            rungs.append(current)
            current = []
    return rungs
