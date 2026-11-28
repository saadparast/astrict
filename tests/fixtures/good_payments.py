"""Fixture: compliant code that must produce ZERO violations.

Every line here was a false positive under the 2.0.0 regex rules.
"""
import ast
import hashlib
import json
import logging
import os
from decimal import Decimal

import requests

API_KEY = os.environ["API_KEY"]
PLACEHOLDER_KEY = "<your-key-here>"
empty_password = ""


def charge(user, amount: Decimal):
    """Set the password from env and charge the card_number on file."""
    price = Decimal("10.99")
    quantity = 2.5
    latency_total = 1.5
    unit_count = 10
    label = "price = 10.99"
    resp = requests.get("https://api.example.com/charge", timeout=10)
    requests.post("https://api.example.com/log", json={"x": 1}, timeout=(3, 30))
    opts = {"timeout": 5}
    requests.get("https://api.example.com/ping", **opts)
    digest = hashlib.sha256(str(amount).encode()).hexdigest()
    return resp, price, quantity, latency_total, unit_count, label, digest


def safe_log(user, cursor, user_id):
    logging.info("password reset email sent")
    logging.info("card_number field was rejected by validation")
    logging.info("payment processed", extra={"user_id": user.id})
    cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
    path = "/tmp/" + str(user_id)
    data = json.loads("{}")
    value = ast.literal_eval("42")
    score = my_evaluator(data)  # noqa: F821  - not eval()
    return path, data, value, score
