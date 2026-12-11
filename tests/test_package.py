import re

import countersign


def test_package_exposes_a_semantic_version():
    """Covers: M0-REQ-01a, M0-REQ-01c"""
    assert re.fullmatch(r"\d+\.\d+\.\d+", countersign.__version__)
