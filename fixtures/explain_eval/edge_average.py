def average(nums):
    if not nums:
        return 0
    total = 0
    for x in nums:
        total += x
    return total / len(nums)
