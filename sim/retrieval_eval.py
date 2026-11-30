"""Measure policy search: recall@3 for BM25 only, vectors only, and fused.

    python -m sim.retrieval_eval

Vectors need OPENAI_API_KEY. Without it, only BM25 is reported.
"""
from shopguard.search import PolicyIndex

QUESTIONS = [
    ("how many days do I have to send something back", "returns#return-window"),
    ("can I return a clearance item", "returns#what-cannot-be-returned"),
    ("when will I get my money back", "returns#refund-timing"),
    ("do I have to pay for the return label", "returns#return-shipping"),
    ("can I get store credit instead of a refund to my card", "returns#refund-method"),
    ("I want a bigger size of the same shirt", "exchanges#what-can-be-exchanged"),
    ("the size I want is sold out", "exchanges#out-of-stock"),
    ("swap my shoes for a jacket", "exchanges#different-product"),
    ("can I cancel my order after it shipped", "shipping#cancelling-an-order"),
    ("I moved, can you send the package somewhere else", "shipping#changing-the-shipping-address"),
    ("how long does delivery take", "shipping#delivery-times"),
    ("tracking says delivered but nothing arrived", "shipping#lost-packages"),
    ("my expensive blender came smashed", "escalation#damaged-items-over-200-dollars"),
    ("will you match the price from another shop", "faq#price-matching"),
    ("is there a warranty if it breaks after a few months", "faq#warranty"),
]


def recall_at_3(index: PolicyIndex, mode: str) -> float:
    hits = 0
    for q, doc_id in QUESTIONS:
        got = [h["doc_id"] for h in index.search(q, k=3, mode=mode)]
        hits += doc_id in got
    return hits / len(QUESTIONS)


def main():
    index = PolicyIndex()
    modes = ["bm25"] + (["vector", "hybrid"] if index.vectors else [])
    print(f"{len(QUESTIONS)} questions")
    for m in modes:
        print(f"recall@3 {m:7s} {recall_at_3(index, m):.0%}")
    off_topic = index.search("what is the capital of france", k=3)
    print(f"off topic query returns {'nothing (good)' if not off_topic else off_topic}")


if __name__ == "__main__":
    main()
