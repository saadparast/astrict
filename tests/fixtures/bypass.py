# Valid, time-boxed bypass — suppresses.
# astrict-ignore global.no-float-money expires=2099-01-01 owner=@lead reason="INC-412 hotfix"
price = 10.99

# Expired bypass — must NOT suppress; CI fails again automatically.
# astrict-ignore global.no-float-money expires=2020-01-01 owner=@lead reason="old"
amount = 5.25

# Malformed: no expires. Must NOT suppress, and must be reported.
# astrict-ignore global.no-float-money reason="forever please"
balance = 1.11

# GLOBAL rule bypass with no owner — rejected.
# astrict-ignore global.no-float-money expires=2099-01-01 reason="no owner"
salary = 2.22
