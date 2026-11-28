"""Fixture: code that SHOULD trigger violations."""
import hashlib
import pickle

import requests

API_KEY = "sk_live_51H8xQ2eZvKYlo2C9abcd"


def charge(user, amount: float):
    price = 10.99
    rate = 1.5
    total_cost = amount * rate
    refund = price / 3
    resp = requests.get("https://api.example.com/charge")
    requests.post(
        "https://api.example.com/log",
        json={"x": 1},
    )
    digest = hashlib.md5(str(amount).encode()).hexdigest()
    return resp, total_cost, refund, digest, price, digest


def leak(user, cursor, user_id):
    import logging
    logging.info(user.password)
    print(user.credit_card_number)
    cursor.execute("SELECT * FROM users WHERE id = " + user_id)
    cursor.execute(f"SELECT * FROM accounts WHERE id = {user_id}")
    return eval("1+1")
