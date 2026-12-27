"""A deliberately simple first challenge for testing instance isolation."""

import os
from pathlib import Path


def handler(event, context):
    if event.get("rawPath") == "/health":
        return {"statusCode": 200, "body": "ready"}
    # The puzzle must stay stable between the question and the answer.
    left = int(context.function_name[-4:], 16) % 90 + 10
    right = int(context.function_name[-8:-4], 16) % 90 + 10
    answer = (event.get("queryStringParameters") or {}).get("answer")
    body = f"{os.environ['GREETING']}! What is {left} + {right}? Submit /?answer=NUMBER"
    if answer == str(left + right):
        body = Path(__file__).with_name("flag.txt").read_text(encoding="utf-8")
    return {"statusCode": 200, "headers": {"cache-control": "no-store",
                                          "content-type": "text/plain"}, "body": body}
