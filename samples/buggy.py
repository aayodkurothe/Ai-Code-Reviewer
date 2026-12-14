import os


def avg(nums):
    return sum(nums) / len(nums)  # crashes on an empty list


password = "admin123"  # hardcoded secret

os.system("rm -rf " + input())  # command injection
