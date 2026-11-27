from hypothesis import assume, given, settings, strategies as st

from pagelog.verify import recheck
from tests.verify.conftest import make_copy, make_receipt

PREV = make_copy("# Pricing\nFree grants: 400000 GB-s per month\n")
COPY = make_copy("# Pricing\nFree grants: 300000 GB-s per month\n")
RECEIPT = make_receipt(COPY, PREV)


@settings(max_examples=500, derandomize=True, deadline=None)
@given(i=st.integers(0, len(COPY) - 1), mask=st.integers(1, 255))
def test_one_changed_byte_gives_mismatch(i, mask):
    changed = COPY[:i] + bytes([COPY[i] ^ mask]) + COPY[i + 1:]
    assert recheck(changed, PREV, RECEIPT)["result"] == "MISMATCH"


@settings(max_examples=500, derandomize=True, deadline=None)
@given(a=st.integers(1, 9999), b=st.integers(1, 9999))
def test_untouched_copy_gives_pass(a, b):
    assume(a != b)
    prev = make_copy(f"# Pricing\nPrice: ${a} per month\n")
    copy = make_copy(f"# Pricing\nPrice: ${b} per month\n")
    r = make_receipt(copy, prev)
    r["diff"] = {"removed": [f"Price: ${a} per month"], "added": [f"Price: ${b} per month"]}
    assert recheck(copy, prev, r)["result"] == "PASS"
